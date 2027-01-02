//! Pairing links, host profiles, credential injection and relay landing validation.

pub mod cloud;
pub mod credentials;
pub mod link;
pub mod profile;
pub mod relay_landing;

pub use cloud::{CloudHostProfile, CLOUD_API_PREFIX};
pub use credentials::CredentialStore;
pub use link::{
    encode_desktop_public_key, parse_pair_token_claims, parse_pairing_link, PairTokenClaimsDto,
    PairingLinkInfo,
};
pub use profile::{HostProfile, MobileChannel, RegisteredProject};
pub use relay_landing::RelayLandingResult;
