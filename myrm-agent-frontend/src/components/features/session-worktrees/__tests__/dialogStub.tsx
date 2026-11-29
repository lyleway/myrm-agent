interface DialogStubProps {
  open: boolean;
  onClose: () => void;
  onDone?: () => void;
}

/** A stand-in for one of the card's dialogs that shows whether it is open and lets a test close or finish it. */
export function dialogStub(exportName: string, testName: string) {
  function Stub({ open, onClose, onDone }: DialogStubProps) {
    return (
      <div data-testid={`${testName}-dialog`} data-open={String(open)}>
        <button type="button" onClick={onClose}>
          close {testName}
        </button>
        {onDone ? (
          <button type="button" onClick={onDone}>
            finish {testName}
          </button>
        ) : null}
      </div>
    );
  }
  return { [exportName]: Stub };
}
