/**
 * [INPUT]
 * - (none)
 *
 * [OUTPUT]
 * - Shared pure-TS client core exports for the Vite SPA and the Expo mobile shell.
 *
 * [POS]
 * Runtime-neutral contracts: app manifests, entry/pairing URLs and native push channel validation. No DOM, React or
 * React Native imports belong here.
 */

export * from './app-manifest';
export * from './entry-url';
export * from './push-channel';
