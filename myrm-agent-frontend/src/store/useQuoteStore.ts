import { create } from 'zustand';

/** The passage handed to the message being sent, which goes back to the composer if that message never reached the agent. */
export interface TakenQuote {
  text: string;
  /** Stages the passage again, once, unless the slot was touched since it was taken (a passage staged, the chat switched). */
  putBack: () => void;
}

interface QuoteState {
  /** The passage selected in an earlier message, staged for the next message the user sends. */
  quote: string | null;
  setQuote: (quote: string) => void;
  clearQuote: () => void;
  /** Hands the staged passage to the message being sent and leaves none staged for the one after it. */
  takeQuote: () => TakenQuote | null;
}

// Counts every write to the slot, so a taken passage can tell whether anything happened to the slot since it left.
let slotRevision = 0;

const useQuoteStore = create<QuoteState>((set, get) => {
  const write = (quote: string | null): void => {
    slotRevision += 1;
    set({ quote });
  };

  return {
    quote: null,
    setQuote: write,
    clearQuote: () => write(null),
    takeQuote: () => {
      const { quote } = get();
      if (quote === null) {
        return null;
      }
      write(null);
      const revisionAtTake = slotRevision;
      return {
        text: quote,
        putBack: () => {
          if (slotRevision === revisionAtTake) {
            write(quote);
          }
        },
      };
    },
  };
});

export default useQuoteStore;
