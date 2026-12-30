import { randomHex } from '@/lib/utils/randomHex';

/** Agent stream request id (`r-…`) used as REST user message id for a single turn. */
export function generateStreamRequestMessageId(): string {
  const timestamp = Date.now().toString(36);
  const microTime = (performance.now() * 1000).toString(36).replace('.', '');
  const random = randomHex(6);
  const counter = ((Math.random() * 0xffff) | 0).toString(36);
  return `r-${timestamp}-${microTime}-${random}-${counter}`;
}
