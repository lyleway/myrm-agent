/**
 * Hanging up OpenAI Realtime while it is still connecting.
 *
 * Real scenario: a first-time user starts a realtime call, the browser asks for the microphone, and the user closes the
 * call overlay before answering. The answer that comes later (or the token, the offer, the SDP reply) must not open a
 * peer connection or keep the microphone, because the UI already shows the call as over.
 */
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  answerToken,
  deferred,
  flush,
  flushFake,
  grantMicrophone,
  installDirectVoiceBrowser,
  liveResources,
  microphoneRequests,
  removeDirectVoiceBrowser,
  resetWorld,
  sdpRequestCount,
  world,
} from './directVoiceKit';
import { useRealtimeVoice } from '../useRealtimeVoice';

const tokenFor = (secret: string) => ({
  client_secret: secret,
  model: 'gpt-realtime',
  voice: 'alloy',
  expires_at: null,
  instructions: null,
  tools: [],
});

const NOTHING_HELD = { peers: 0, sockets: 0, audioContexts: 0, microphoneTracks: 0, audioElements: 0 };
const ONE_LIVE_CALL = { ...NOTHING_HELD, peers: 1, microphoneTracks: 1, audioElements: 1 };

describe('useRealtimeVoice hang-up while connecting', () => {
  const onError = vi.fn();
  const onFallback = vi.fn();

  const start = () =>
    renderHook(() => useRealtimeVoice({ enabled: true, onError, onFallback, fallbackTimeoutMs: 300 }));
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
  const sdpAnswer = (text: () => Promise<string> = async () => 'answer-sdp') => ({ ok: true, status: 200, text });
  const upToSdpRequest = async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('secret-A'));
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

    await answerToken(0, tokenFor('secret-A'));

    expect(world.peers).toHaveLength(0);
    expect(microphoneRequests()).toBe(0);
    expect(sdpRequestCount()).toBe(0);
    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('releases the microphone that arrives after the hang-up, with the peer connection and audio element', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('secret-A'));
    expect(microphoneRequests()).toBe(1);
    hangUp(hook);

    await grantMicrophone(0);

    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(world.peers[0].addTrack).not.toHaveBeenCalled();
    expect(sdpRequestCount()).toBe(0);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('releases the same things when the component unmounts during the microphone prompt', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('secret-A'));
    hook.unmount();

    await grantMicrophone(0);

    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(sdpRequestCount()).toBe(0);
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('sends no SDP request when the hang-up comes while the offer is being made', async () => {
    world.offerGate = deferred<void>();
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('secret-A'));
    await grantMicrophone(0);
    hangUp(hook);

    world.offerGate.resolve();
    await flush();

    expect(sdpRequestCount()).toBe(0);
    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('reports nothing when the offer fails because the peer connection was closed under it', async () => {
    world.offerGate = deferred<void>();
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('secret-A'));
    await grantMicrophone(0);
    hangUp(hook);

    world.offerGate.reject(new DOMException('The peer connection is closed', 'InvalidStateError'));
    await flush();

    expect(sdpRequestCount()).toBe(0);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('reads and applies no answer when the hang-up comes while the SDP request is out', async () => {
    const hook = await upToSdpRequest();
    expect(sdpRequestCount()).toBe(1);
    hangUp(hook);
    const readBody = vi.fn(async () => 'answer-sdp');

    world.sdpRequests[0].answer.resolve(sdpAnswer(readBody));
    await flush();

    expect(readBody).not.toHaveBeenCalled();
    expect(world.peers[0].setRemoteDescription).not.toHaveBeenCalled();
    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('applies no answer when the hang-up comes while the answer is being read', async () => {
    const hook = await upToSdpRequest();
    const body = deferred<string>();
    world.sdpRequests[0].answer.resolve(sdpAnswer(() => body.promise));
    await flush();
    hangUp(hook);

    body.resolve('answer-sdp');
    await flush();

    expect(world.peers[0].setRemoteDescription).not.toHaveBeenCalled();
    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('ignores what the data channel of the call the user left still delivers', async () => {
    const hook = await upToSdpRequest();
    hangUp(hook);

    act(() => {
      world.peers[0].channel.emit('open');
      world.peers[0].channel.emit('message', { data: JSON.stringify({ type: 'response.created' }) });
    });

    expect(hook.result.current.state).toBe('idle');
  });

  it('ignores a connection failure reported after the hang-up', async () => {
    const hook = await upToSdpRequest();
    hangUp(hook);

    act(() => {
      world.peers[0].connectionState = 'failed';
      world.peers[0].emit('connectionstatechange');
    });

    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
  });

  it('reports nothing when the microphone prompt is refused after the hang-up', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('secret-A'));
    hangUp(hook);

    world.microphonePrompts[0].answer.reject(new DOMException('Permission denied', 'NotAllowedError'));
    await flush();

    expect(liveResources()).toEqual(NOTHING_HELD);
    expect(hook.result.current.state).toBe('idle');
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('keeps only the second attempt when the user hangs up and calls again before the first one answers', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('secret-A'));
    hangUp(hook);
    await connect(hook);
    await answerToken(1, tokenFor('secret-B'));
    expect(microphoneRequests()).toBe(2);

    const lateFirst = await grantMicrophone(0);
    const second = await grantMicrophone(1);

    expect(lateFirst.tracks.every((track) => !track.live)).toBe(true);
    expect(second.tracks.every((track) => track.live)).toBe(true);
    expect(world.peers.map((peer) => peer.closed)).toEqual([true, false]);
    expect(liveResources()).toEqual(ONE_LIVE_CALL);
    expect(world.sdpRequests.map((request) => request.secret)).toEqual(['secret-B']);
    expect(onError).not.toHaveBeenCalled();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it('releases the first attempt when connect is called again without a hang-up in between', async () => {
    const hook = start();
    await connect(hook);
    await answerToken(0, tokenFor('secret-A'));
    await connect(hook);
    await answerToken(1, tokenFor('secret-B'));

    await grantMicrophone(0);
    await grantMicrophone(1);

    expect(world.peers.map((peer) => peer.closed)).toEqual([true, false]);
    expect(liveResources()).toEqual(ONE_LIVE_CALL);
    expect(world.sdpRequests.map((request) => request.secret)).toEqual(['secret-B']);
  });

  describe('the fallback timer', () => {
    beforeEach(() => {
      vi.useFakeTimers();
    });

    it('of an attempt the user left offers no fallback', async () => {
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('secret-A'), flushFake);
      await grantMicrophone(0, flushFake);
      hangUp(hook);

      await advance(1000);

      expect(onFallback).not.toHaveBeenCalled();
      expect(hook.result.current.state).toBe('idle');
    });

    it('of an attempt the user left does not tear down the attempt that followed', async () => {
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('secret-A'), flushFake);
      await grantMicrophone(0, flushFake);
      await advance(100);
      hangUp(hook);
      await connect(hook);
      await answerToken(1, tokenFor('secret-B'), flushFake);
      await grantMicrophone(1, flushFake);

      // The first attempt's timer is due at 300 ms, the second one's at 400 ms.
      await advance(250);
      expect(onFallback).not.toHaveBeenCalled();
      expect(world.peers[1].closed).toBe(false);

      await advance(100);
      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(world.peers[1].closed).toBe(true);
    });
  });

  describe('a connection the user stays on', () => {
    it('applies the answer and listens once the data channel opens', async () => {
      const hook = await upToSdpRequest();

      world.sdpRequests[0].answer.resolve(sdpAnswer());
      await flush();
      act(() => world.peers[0].channel.emit('open'));

      expect(world.peers[0].setRemoteDescription).toHaveBeenCalledWith({ type: 'answer', sdp: 'answer-sdp' });
      expect(hook.result.current.state).toBe('listening');
      expect(liveResources()).toEqual(ONE_LIVE_CALL);
      expect(onError).not.toHaveBeenCalled();
    });

    it('reports the refusal and offers the fallback when the SDP request is refused', async () => {
      const hook = await upToSdpRequest();

      world.sdpRequests[0].answer.resolve({ ok: false, status: 401, text: async () => '' });
      await flush();

      expect(onError).toHaveBeenCalledWith('WebRTC SDP exchange failed: 401');
      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(hook.result.current.state).toBe('idle');
      expect(liveResources()).toEqual(NOTHING_HELD);
    });

    it('reports the refusal and offers the fallback when the microphone prompt is refused', async () => {
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('secret-A'));

      world.microphonePrompts[0].answer.reject(new Error('Permission denied'));
      await flush();

      expect(onError).toHaveBeenCalledWith('Permission denied');
      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(hook.result.current.state).toBe('idle');
      expect(liveResources()).toEqual(NOTHING_HELD);
    });

    it('reports a lost connection', async () => {
      const hook = await upToSdpRequest();
      world.sdpRequests[0].answer.resolve(sdpAnswer());
      await flush();

      act(() => {
        world.peers[0].connectionState = 'failed';
        world.peers[0].emit('connectionstatechange');
      });

      expect(hook.result.current.state).toBe('error');
      expect(onError).toHaveBeenCalledWith('WebRTC connection lost');
    });

    it('offers the fallback when the peer connection never connects', async () => {
      vi.useFakeTimers();
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('secret-A'), flushFake);
      await grantMicrophone(0, flushFake);

      await advance(300);

      expect(onFallback).toHaveBeenCalledTimes(1);
      expect(hook.result.current.state).toBe('idle');
      expect(liveResources()).toEqual(NOTHING_HELD);
    });

    it('does not offer the fallback once the peer connection has connected', async () => {
      vi.useFakeTimers();
      const hook = start();
      await connect(hook);
      await answerToken(0, tokenFor('secret-A'), flushFake);
      await grantMicrophone(0, flushFake);
      act(() => {
        world.peers[0].connectionState = 'connected';
        world.peers[0].emit('connectionstatechange');
      });

      await advance(1000);

      expect(onFallback).not.toHaveBeenCalled();
      expect(world.peers[0].closed).toBe(false);
      expect(hook.result.current.state).toBe('connecting');
    });
  });
});
