import { beforeEach, describe, expect, it } from 'vitest';
import useQuoteStore from '@/store/useQuoteStore';

describe('useQuoteStore', () => {
  beforeEach(() => {
    useQuoteStore.getState().clearQuote();
  });

  it('hands the staged passage to the message being sent and leaves none for the next one', () => {
    useQuoteStore.getState().setQuote('a passage');

    expect(useQuoteStore.getState().takeQuote()?.text).toBe('a passage');
    expect(useQuoteStore.getState().quote).toBeNull();
    expect(useQuoteStore.getState().takeQuote()).toBeNull();
  });

  it('puts a taken passage back while nothing has touched the slot since', () => {
    useQuoteStore.getState().setQuote('a passage');
    const taken = useQuoteStore.getState().takeQuote();

    taken?.putBack();

    expect(useQuoteStore.getState().quote).toBe('a passage');
  });

  it('puts a taken passage back once: a second put-back cannot stage it over a later message', () => {
    useQuoteStore.getState().setQuote('a passage');
    const first = useQuoteStore.getState().takeQuote();
    first?.putBack();
    useQuoteStore.getState().takeQuote();

    first?.putBack();

    expect(useQuoteStore.getState().quote).toBeNull();
  });

  it('keeps a passage the user staged after the take', () => {
    useQuoteStore.getState().setQuote('a passage');
    const taken = useQuoteStore.getState().takeQuote();
    useQuoteStore.getState().setQuote('a newer passage');

    taken?.putBack();

    expect(useQuoteStore.getState().quote).toBe('a newer passage');
  });

  it('does not put a passage back after the slot was emptied, as opening another chat does', () => {
    useQuoteStore.getState().setQuote('a passage');
    const taken = useQuoteStore.getState().takeQuote();
    useQuoteStore.getState().clearQuote();

    taken?.putBack();

    expect(useQuoteStore.getState().quote).toBeNull();
  });
});
