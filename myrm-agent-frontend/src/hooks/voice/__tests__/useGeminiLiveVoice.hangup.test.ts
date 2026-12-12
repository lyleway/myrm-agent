/**
 * Hanging up Gemini Live while it is still connecting.
 *
 * Real scenario: the user starts a Gemini Live call, the browser asks for the microphone, and the user closes the call
 * overlay before answering. Whatever arrives later (token, microphone, socket handshake, socket errors) must not open a
 * socket, send a setup message, keep the microphone, or report a failure for a call that already ended.
 */
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  FakeSocket,
  answerToken,
  flush,
  flushFake,
  grantMicrophone,
  installDirectVoiceBrowser,
  liveResources,
  microphoneRequests,
  removeDirectVoiceBrowser,
  resetWorld,
  world,
} from './directVoiceKit';
import { useGeminiLiveVoice } from '../useGeminiLiveVoice';

const tokenFor = (name: string) => ({
  ws_url: `wss://live.test/${name}`,
  model: `gemini-${name}`,
  instructions: null,
  tools: [],
});

const NOTHING_HELD = { peers: 0, sockets: 0, audioContexts: 0, microphoneTracks: 0, audioElements: 0 };
const ONE_LIVE_CALL = { ...NOTHING_HELD, sockets: 1, audioContexts: 1, microphoneTracks: 1 };
const CONNECT_TIMEOUT_MS = 5000;

describe('useGeminiLiveVoice hang-up while connecting', () => {
  const onError = vi.fn();
  const onFallback = vi.fn();

  const start = () => renderHook(() => useGeminiLiveVoice({ enabled: true, onError, onFallback }));
  type Hook = ReturnType<typeof start>;

  const connect = (hook: Hook) =>
    act(async () => {
      void hook.result.current.connect();
    });
  const hangUp = (hook: Hook) => act(() => hook.result.current.disconnect());
  const advance = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  const setupModels = (index: number) => world.sockets[index].sent.map((raw) => JSON.parse(raw).setup.model);
  const upToSocket = async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('A'));
    await grantMicrophone(0);
    return hook;
  };

  beforeEach(() => {
    resetWorld();
    onError.mockClear();
    onFallback.mockClear();
    installDirectVoiceBrowser();
  });

  afterEach(() => {
    vi.useRealTimers();
    removeDirectVoiceBrowser();
  });

  it('creates nothing and asks for nothing when the token arrives after the hang-up', async () => {
    const hook = start();
    await connect(hook);
    hangUp(hook);

    await answerToken(0, tokenFor('A'));

    expect(world.audioContexts).toHaveLength(0);
    expect(world.sockets).toHaveLength(0);
    expect(microphoneRequests()).toBe(0);
    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('releases the microphone that arrives after the hang-up and opens no socket', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('A'));
    expect(microphoneRequests()).toBe(1);
    hangUp(hook);

    await grantMicrophone(0);

    expect(world.sockets).toHaveLength(0);
    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('releases the same things when the component unmounts during the microphone prompt', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('A'));
    hook.unmount();

    await grantMicrophone(0);

    expect(world.sockets).toHaveLength(0);
    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('reports nothing when the microphone prompt is refused after the hang-up', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('A'));
    hangUp(hook);

    world.microphonePrompts[0].answer.reject(new DOMException('Permission denied', 'NotAllowedError'));
    await flush();

    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('sends no setup when the socket handshake completes after the hang-up', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('A'));
    await grantMicrophone(0);
    expect(world.sockets).toHaveLength(1);
    hangUp(hook);

    act(() => world.sockets[0].emit('open'));

    expect(world.sockets[0].close).toHaveBeenCalled();
    expect(world.sockets[0].sent).toEqual([]);
    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(hook.result.current.state).toBe('idle');
  });

  it('reports nothing when the socket the user hung up on errors and closes', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('A'));
    await grantMicrophone(0);
    hangUp(hook);

    act(() => {
      world.sockets[0].emit('error');
      world.sockets[0].emit('close');
    });

    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('ignores what the socket of the call the user left still delivers', async () => {
    const hook = await upToSocket();
    act(() => world.sockets[0].open());
    hangUp(hook);

    act(() => world.sockets[0].emit('message', { data: JSON.stringify({ setupComplete: {} }) }));
    await flush();

    expect(hook.result.current.state).toBe('idle');
    expect(world.audioContexts[0].createScriptProcessor).not.toHaveBeenCalled();
  });

  it('keeps only the second attempt when the user hangs up and calls again before the first one answers', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('A'));
    hangUp(hook);
    await connect(hook);
    await answerToken(1, tokenFor('B'));
    expect(microphoneRequests()).toBe(2);

    const lateFirst = await grantMicrophone(0);
    const second = await grantMicrophone(1);

    expect(lateFirst.tracks.every((track) => !track.live)).toBe(true);
    expect(second.tracks.every((track) => track.live)).toBe(true);
    expect(world.audioContexts.map((context) => context.closed)).toEqual([true, false]);
    expect(world.sockets.map((socket) => socket.url)).toEqual(['wss://live.test/B']);
    expect(liveResources()).toEqual(ONE_LIVE_CALL);

    act(() => world.sockets[0].open());
    expect(setupModels(0)).toEqual(['models/gemini-B']);
  });

  it('releases the first attempt when connect is called again without a hang-up in between', async () => {
    const hook = await upToSocket();
    await connect(hook);
    await answerToken(1, tokenFor('B'));
    await grantMicrophone(1);

    expect(world.sockets.map((socket) => socket.url)).toEqual(['wss://live.test/A', 'wss://live.test/B']);
    expect(world.sockets.map((socket) => socket.readyState === FakeSocket.CLOSED)).toEqual([true, false]);
    expect(world.audioContexts.map((context) => context.closed)).toEqual([true, false]);
    expect(world.streams.map((stream) => stream.tracks[0].live)).toEqual([false, true]);
    expect(liveResources()).toEqual(ONE_LIVE_CALL);
  });

  it('keeps the second attempt when the first attempt socket reports its end late', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('A'));
    await grantMicrophone(0);
    hangUp(hook);
    await connect(hook);
    await answerToken(1, tokenFor('B'));
    await grantMicrophone(1);

    act(() => {
      world.sockets[0].emit('error');
      world.sockets[0].emit('close');
    });

    expect(world.sockets[1].close).not.toHaveBeenCalled();
    expect(liveResources()).toEqual(ONE_LIVE_CALL);
    expect(hook.result.current.state).toBe('connecting');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  describe('the connect timer', () => {
    beforeEach(() => {
      vi.useFakeTimers();
    });

    it('of an attempt the user left offers no fallback', async () => {
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('A'), flushFake);
      await grantMicrophone(0, flushFake);
      hangUp(hook);

      await advance(CONNECT_TIMEOUT_MS * 2);

      expect(onFallback).not.toHaveBeenCalled();
      expect(hook.result.current.state).toBe('idle');
    });

    it('of an attempt the user left does not tear down the attempt that followed', async () => {
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('A'), flushFake);
      await grantMicrophone(0, flushFake);
      await advance(1000);
      hangUp(hook);
      await connect(hook);
      await answerToken(1, tokenFor('B'), flushFake);
      await grantMicrophone(1, flushFake);

      // The first attempt's timer is due at 5 s, the second one's at 6 s.
      await advance(CONNECT_TIMEOUT_MS - 1000 + 500);
      expect(onFallback).not.toHaveBeenCalled();
      expect(world.sockets[1].close).not.toHaveBeenCalled();

      await advance(1000);
      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(world.sockets[1].close).toHaveBeenCalled();
    });
  });

  describe('a connection the user stays on', () => {
    it('sends the setup when the socket opens and listens once the server confirms it', async () => {
      const hook = await upToSocket();

      act(() => world.sockets[0].open());
      expect(setupModels(0)).toEqual(['models/gemini-A']);
      act(() => world.sockets[0].emit('message', { data: JSON.stringify({ setupComplete: {} }) }));
      await flush();

      expect(hook.result.current.state).toBe('listening');
      expect(world.audioContexts[0].createScriptProcessor).toHaveBeenCalled();
      expect(liveResources()).toEqual(ONE_LIVE_CALL);
      expect(onError).not.toHaveBeenCalled();
    });

    it('reports the failure and offers the fallback when the socket errors', async () => {
      const hook = await upToSocket();

      act(() => world.sockets[0].emit('error'));

      expect(onError).toHaveBeenCalledWith('Gemini Live WebSocket error');
      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(hook.result.current.state).toBe('idle');
      expect(liveResources()).toEqual(NOTHING_HELD);
    });

    it('reports the refusal and offers the fallback when the microphone prompt is refused', async () => {
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('A'));

      world.microphonePrompts[0].answer.reject(new Error('Permission denied'));
      await flush();

      expect(onError).toHaveBeenCalledWith('Permission denied');
      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(hook.result.current.state).toBe('idle');
      expect(liveResources()).toEqual(NOTHING_HELD);
    });

    it('goes idle when the socket closes', async () => {
      const hook = await upToSocket();
      act(() => world.sockets[0].open());

      act(() => world.sockets[0].emit('close'));

      expect(hook.result.current.state).toBe('idle');
      expect(onError).not.toHaveBeenCalled();
    });

    it('offers the fallback when the socket never opens', async () => {
      vi.useFakeTimers();
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('A'), flushFake);
      await grantMicrophone(0, flushFake);

      await advance(CONNECT_TIMEOUT_MS);

      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(hook.result.current.state).toBe('idle');
      expect(liveResources()).toEqual(NOTHING_HELD);
    });

    it('does not offer the fallback once the socket has opened', async () => {
      vi.useFakeTimers();
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('A'), flushFake);
      await grantMicrophone(0, flushFake);
      act(() => world.sockets[0].open());

      await advance(CONNECT_TIMEOUT_MS * 2);

      expect(onFallback).not.toHaveBeenCalled();
      expect(world.sockets[0].close).not.toHaveBeenCalled();
      expect(hook.result.current.state).toBe('connecting');
    });
  });
});
