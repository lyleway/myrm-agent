/**
 * SPA activity tracker - registered as an init script by the context factory, so it runs in every document of a context.
 * Numbers fetch/XHR requests, marks the start of each user gesture, and reports when routing, DOM mutations and
 * requests have been quiet for a moment.
 */

(function() {
    if (window.__myrm_spa_tracker_initialized) return;
    window.__myrm_spa_tracker_initialized = true;

    // Tracked requests are numbered and kept in a set, so a waiter can tell the requests one user gesture started
    // from the ones already in flight (wait/_action_settle.py reads this state).
    window.__myrm_spa_state = {
        pending: new Set(),
        requestSeq: 0,
        lastRequestEnd: -Infinity,
        gestureSeq: 0,
        gestureTime: -Infinity,
        get inflightRequests() { return this.pending.size; },
        lastMutationTime: performance.now(),
        lastRouteTime: performance.now(),
        stable: false
    };

    // Network tracking (fetch/XHR)
    function trackRequest() {
        const id = ++window.__myrm_spa_state.requestSeq;
        window.__myrm_spa_state.pending.add(id);
        window.__myrm_spa_state.stable = false;
        return id;
    }

    function untrackRequest(id) {
        window.__myrm_spa_state.pending.delete(id);
        window.__myrm_spa_state.lastRequestEnd = performance.now();
    }

    // Ignore common noise/heartbeat/analytics requests: beacons and long-lived channels never settle. Whole path
    // segments only, so /login, /logout and /tracking stay tracked.
    const NOISE_SEGMENT = /\/(ping|heartbeat|analytics|metrics|track|log|ws|socket(\.io)?)(\/|$)/i;
    function isNoise(url) {
        try {
            return NOISE_SEGMENT.test(new URL(url, location.href).pathname);
        } catch (e) {
            return false;
        }
    }

    const originalFetch = window.fetch;
    window.fetch = new Proxy(originalFetch, {
        apply: function(target, thisArg, argumentsList) {
            const url = argumentsList[0] instanceof Request ? argumentsList[0].url : String(argumentsList[0]);
            if (isNoise(url)) {
                return Reflect.apply(target, thisArg, argumentsList);
            }
            const id = trackRequest();
            return Reflect.apply(target, thisArg, argumentsList).finally(() => untrackRequest(id));
        }
    });

    const originalXHR = window.XMLHttpRequest.prototype.send;
    window.XMLHttpRequest.prototype.send = new Proxy(originalXHR, {
        apply: function(target, thisArg, argumentsList) {
            const id = trackRequest();
            thisArg.addEventListener('loadend', () => untrackRequest(id));
            return Reflect.apply(target, thisArg, argumentsList);
        }
    });

    // Routing interception
    const originalPushState = history.pushState;
    const originalReplaceState = history.replaceState;
    
    function notifyRouteChanged() {
        window.__myrm_spa_state.lastRouteTime = performance.now();
        window.__myrm_spa_state.stable = false;
    }

    history.pushState = new Proxy(originalPushState, {
        apply: function(target, thisArg, argumentsList) {
            notifyRouteChanged();
            return Reflect.apply(target, thisArg, argumentsList);
        }
    });
    history.replaceState = new Proxy(originalReplaceState, {
        apply: function(target, thisArg, argumentsList) {
            notifyRouteChanged();
            return Reflect.apply(target, thisArg, argumentsList);
        }
    });
    window.addEventListener('popstate', notifyRouteChanged);
    window.addEventListener('hashchange', notifyRouteChanged);

    // Mutation observer
    const mo = new MutationObserver(() => {
        window.__myrm_spa_state.lastMutationTime = performance.now();
        window.__myrm_spa_state.stable = false;
    });
    // Start observing when document body is available
    const startObserver = () => {
        if (document.body) {
            mo.observe(document.body, { childList: true, subtree: true, attributes: true, characterData: true });
        } else {
            setTimeout(startObserver, 50);
        }
    };
    startObserver();

    // Stability checker loop
    setInterval(() => {
        const now = performance.now();
        const timeSinceMutation = now - window.__myrm_spa_state.lastMutationTime;
        const timeSinceRoute = now - window.__myrm_spa_state.lastRouteTime;
        
        if (window.__myrm_spa_state.inflightRequests === 0 && timeSinceMutation > 500 && timeSinceRoute > 500) {
            if (!window.__myrm_spa_state.stable) {
                window.__myrm_spa_state.stable = true;
                if (window.__myrm_spa_stable_resolve) {
                    window.__myrm_spa_stable_resolve();
                    window.__myrm_spa_stable_resolve = null;
                }
                if (window.myrmSpaStableNotify) {
                    window.myrmSpaStableNotify().catch(() => {});
                }
            }
        } else {
            window.__myrm_spa_state.stable = false;
        }
    }, 100);

    // Gesture marking
    // The input events of one user action arrive close together (a click is pointerdown..click, typing is a key per
    // character). The requests it causes are the ones numbered after the first event of the burst.
    const GESTURE_GAP_MS = 400;
    const markGesture = () => {
        const state = window.__myrm_spa_state;
        const now = performance.now();
        if (now - state.gestureTime > GESTURE_GAP_MS) {
            state.gestureSeq = state.requestSeq;
        }
        state.gestureTime = now;
    };
    ['pointerdown', 'keydown', 'input', 'change', 'click'].forEach((type) => {
        window.addEventListener(type, markGesture, { capture: true, passive: true });
    });
})();
