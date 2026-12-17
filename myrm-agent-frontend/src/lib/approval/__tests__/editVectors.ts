import raw from '@shared/config/approval_edit_vectors.json';

/**
 * One case of the edit-then-approve contract, the file the harness is held to as well
 * (`shared/config/approval_edit_vectors.json`): `shown` is the card's input, `edits` the field texts the person
 * changed, `payload` what the card sends back (null for no edit) and `invalid` the fields it refuses.
 */
export interface EditVector {
  id: string;
  shown: Record<string, unknown>;
  edits: Record<string, string>;
  payload: Record<string, unknown> | null;
  invalid: string[];
}

// TypeScript reads the file as a union of one literal per case, in which every case lacks the other cases' keys.
export const EDIT_VECTORS = raw.vectors as unknown as readonly EditVector[];

export function editVectorById(id: string): EditVector {
  const vector = EDIT_VECTORS.find((candidate) => candidate.id === id);
  if (!vector) {
    throw new Error(`The edit vectors have no ${id}`);
  }
  return vector;
}
