//! Sliding replay window for frame counters.
//!
//! Bit `offset` of the bitset means counter `top - offset` was committed. Acceptance only inspects the window;
//! committing happens after authentication so a forged frame can never move it.

use crate::crypto::noise::COUNTER_LIMIT;
use crate::error::CoreError;

/// Counters this wide are remembered; wider than WireGuard's 8192 so a slow response survives a chatty event stream.
pub const REPLAY_WINDOW_SIZE: usize = 65_536;

#[derive(Debug, Clone)]
pub struct ReplayWindow {
    size: usize,
    top: i64,
    seen: Vec<u64>,
}

impl ReplayWindow {
    pub fn new(size: usize) -> Result<Self, CoreError> {
        if size == 0 {
            return Err(CoreError::Crypto {
                detail: "replay window size must be positive".to_string(),
            });
        }
        let words = size.div_ceil(64);
        Ok(Self {
            size,
            top: -1,
            seen: vec![0; words],
        })
    }

    /// Whether `counter` is inside the representable range and not already committed inside the window.
    pub fn accepts(&self, counter: u64) -> bool {
        if counter >= COUNTER_LIMIT {
            return false;
        }
        let counter = counter as i64;
        if counter > self.top {
            return true;
        }
        let offset = (self.top - counter) as usize;
        offset < self.size && !self.is_set(offset)
    }

    /// Remember an accepted (and authenticated) counter.
    pub fn commit(&mut self, counter: u64) {
        if counter >= COUNTER_LIMIT {
            return;
        }
        let counter = counter as i64;
        if counter > self.top {
            let shift = (counter - self.top) as u64;
            if shift >= self.size as u64 {
                self.seen.fill(0);
            } else {
                self.shift_left(shift as usize);
            }
            self.seen[0] |= 1;
            self.top = counter;
            self.mask_tail();
            return;
        }
        let offset = (self.top - counter) as usize;
        if offset < self.size {
            self.seen[offset / 64] |= 1u64 << (offset % 64);
        }
    }

    fn is_set(&self, offset: usize) -> bool {
        (self.seen[offset / 64] >> (offset % 64)) & 1 != 0
    }

    /// Shift the bitset toward larger offsets, word by word. Every read is of a word not yet written.
    fn shift_left(&mut self, shift: usize) {
        let word_shift = shift / 64;
        let bit_shift = (shift % 64) as u32;
        let len = self.seen.len();
        for index in (0..len).rev() {
            let mut value = match index.checked_sub(word_shift) {
                Some(source) if source < len => self.seen[source] << bit_shift,
                _ => 0,
            };
            if bit_shift != 0 {
                if let Some(source) = index.checked_sub(word_shift + 1) {
                    if source < len {
                        value |= self.seen[source] >> (64 - bit_shift);
                    }
                }
            }
            self.seen[index] = value;
        }
    }

    fn mask_tail(&mut self) {
        let remainder = self.size % 64;
        if remainder != 0 {
            if let Some(last) = self.seen.last_mut() {
                *last &= (1u64 << remainder) - 1;
            }
        }
    }
}
