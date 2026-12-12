(function () {
    'use strict';

    var INITIAL_RETRY_MS = 5000;
    var MAX_RETRY_MS = 30000;
    var ICE_GATHER_TIMEOUT_MS = 1200;
    var DISCONNECT_GRACE_MS = 3500;

    function waitForIceGathering(pc, timeoutMs) {
        return new Promise(function (resolve) {
            if (pc.iceGatheringState === 'complete') {
                resolve();
                return;
            }
            var settled = false;
            var timer = setTimeout(finish, timeoutMs);

            function finish() {
                if (settled) {
                    return;
                }
                settled = true;
                clearTimeout(timer);
                pc.removeEventListener('icegatheringstatechange', onStateChange);
                resolve();
            }

            function onStateChange() {
                if (pc.iceGatheringState === 'complete') {
                    finish();
                }
            }

            pc.addEventListener('icegatheringstatechange', onStateChange);
        });
    }

    function createSession(frameEl, cameraConfig, options) {
        var videoEl = frameEl.querySelector('video.camera-webrtc');
        var cameraId = cameraConfig.id;
        var basePath = (options && options.basePath) || '/';

        var pc = null;
        var mediaStream = null;
        var stopped = false;
        var active = false;
        var hasAudio = false;
        var retryDelay = INITIAL_RETRY_MS;
        var retryTimer = null;
        var disconnectTimer = null;
        var fpsTimer = null;
        var lastFrames = 0;
        var lastFpsTime = 0;

        function clearTimers() {
            if (retryTimer) {
                clearTimeout(retryTimer);
                retryTimer = null;
            }
            if (disconnectTimer) {
                clearTimeout(disconnectTimer);
                disconnectTimer = null;
            }
            if (fpsTimer) {
                clearInterval(fpsTimer);
                fpsTimer = null;
            }
        }

        function closePeer() {
            if (disconnectTimer) {
                clearTimeout(disconnectTimer);
                disconnectTimer = null;
            }
            if (fpsTimer) {
                clearInterval(fpsTimer);
                fpsTimer = null;
            }
            if (pc) {
                try {
                    pc.ontrack = null;
                    pc.oniceconnectionstatechange = null;
                    pc.onconnectionstatechange = null;
                    pc.close();
                }
                catch (e) {
                    /* ignore close errors */
                }
                pc = null;
            }
            mediaStream = null;
            if (videoEl) {
                try {
                    videoEl.pause();
                    videoEl.srcObject = null;
                }
                catch (e) {
                    /* ignore video cleanup errors */
                }
            }
        }

        function notifyAudio() {
            if (options && options.onAudioState) {
                options.onAudioState(hasAudio, videoEl ? Boolean(videoEl.muted) : true);
            }
        }

        function startFpsMonitor() {
            if (!videoEl || fpsTimer) {
                return;
            }
            lastFrames = 0;
            lastFpsTime = performance.now();

            fpsTimer = setInterval(function () {
                if (!active || !videoEl || stopped) {
                    return;
                }
                if (typeof videoEl.getVideoPlaybackQuality === 'function') {
                    var quality = videoEl.getVideoPlaybackQuality();
                    var now = performance.now();
                    var elapsed = (now - lastFpsTime) / 1000;
                    if (elapsed > 0.25) {
                        var delta = quality.totalVideoFrames - lastFrames;
                        if (lastFrames > 0 && delta >= 0 && options && options.onFps) {
                            options.onFps(delta / elapsed);
                        }
                        lastFrames = quality.totalVideoFrames;
                        lastFpsTime = now;
                    }
                }
            }, 1000);
        }

        function triggerFallback(reason) {
            if (stopped) {
                return;
            }
            var wasActive = active;
            active = false;
            hasAudio = false;
            closePeer();
            notifyAudio();

            if (options && options.onFallback) {
                options.onFallback(reason, wasActive);
            }

            if (!stopped && !retryTimer) {
                var delay = retryDelay;
                retryDelay = Math.min(MAX_RETRY_MS, retryDelay * 2);
                retryTimer = setTimeout(function () {
                    retryTimer = null;
                    if (!stopped) {
                        connect();
                    }
                }, delay);
            }
        }

        function onVideoMetadata() {
            if (!videoEl || stopped) {
                return;
            }
            if (videoEl.videoWidth > 0 && videoEl.videoHeight > 0 && options && options.onDimensions) {
                options.onDimensions(videoEl.videoWidth, videoEl.videoHeight);
            }
        }

        function onVideoPlaying() {
            if (stopped || !pc) {
                return;
            }
            active = true;
            retryDelay = INITIAL_RETRY_MS;
            if (disconnectTimer) {
                clearTimeout(disconnectTimer);
                disconnectTimer = null;
            }
            onVideoMetadata();
            if (options && options.onActive) {
                options.onActive();
            }
            notifyAudio();
            startFpsMonitor();
        }

        if (videoEl) {
            videoEl.addEventListener('loadedmetadata', onVideoMetadata);
            videoEl.addEventListener('resize', onVideoMetadata);
            videoEl.addEventListener('playing', onVideoPlaying);
        }

        function connect() {
            if (stopped || !videoEl) {
                return;
            }
            if (typeof window.RTCPeerConnection !== 'function') {
                if (options && options.onFallback) {
                    options.onFallback('WebRTC unsupported', false);
                }
                return;
            }

            closePeer();

            var localPc;
            try {
                localPc = new window.RTCPeerConnection({
                    iceServers: [{urls: 'stun:stun.l.google.com:19302'}]
                });
            }
            catch (e) {
                triggerFallback('PeerConnection init failed');
                return;
            }

            pc = localPc;
            mediaStream = new window.MediaStream();

            localPc.addTransceiver('video', {direction: 'recvonly'});
            localPc.addTransceiver('audio', {direction: 'recvonly'});

            localPc.ontrack = function (event) {
                if (stopped || pc !== localPc) {
                    return;
                }
                if (event.track) {
                    if (event.track.kind === 'audio') {
                        hasAudio = true;
                        notifyAudio();
                    }
                    mediaStream.addTrack(event.track);
                }
                if (videoEl.srcObject !== mediaStream) {
                    videoEl.srcObject = mediaStream;
                }
                var playPromise = videoEl.play();
                if (playPromise && typeof playPromise.catch === 'function') {
                    playPromise.catch(function () {
                        /* autoplay fallback: keep muted and retry */
                        videoEl.muted = true;
                        notifyAudio();
                        videoEl.play().catch(function () {});
                    });
                }
            };

            function handleConnectionState() {
                if (stopped || pc !== localPc) {
                    return;
                }
                var iceState = localPc.iceConnectionState;
                var connState = localPc.connectionState;

                if (iceState === 'failed' || iceState === 'closed' || connState === 'failed' || connState === 'closed') {
                    triggerFallback('WebRTC connection failed');
                }
                else if (iceState === 'disconnected' || connState === 'disconnected') {
                    if (!disconnectTimer) {
                        disconnectTimer = setTimeout(function () {
                            disconnectTimer = null;
                            if (!stopped && pc === localPc &&
                                (localPc.iceConnectionState === 'disconnected' ||
                                 localPc.iceConnectionState === 'failed' ||
                                 localPc.connectionState === 'disconnected' ||
                                 localPc.connectionState === 'failed')) {
                                triggerFallback('WebRTC disconnected');
                            }
                        }, DISCONNECT_GRACE_MS);
                    }
                }
                else if (iceState === 'connected' || iceState === 'completed' || connState === 'connected') {
                    if (disconnectTimer) {
                        clearTimeout(disconnectTimer);
                        disconnectTimer = null;
                    }
                }
            }

            localPc.oniceconnectionstatechange = handleConnectionState;
            localPc.onconnectionstatechange = handleConnectionState;

            localPc.createOffer()
                .then(function (offer) {
                    if (stopped || pc !== localPc) {
                        return null;
                    }
                    return localPc.setLocalDescription(offer).then(function () {
                        return waitForIceGathering(localPc, ICE_GATHER_TIMEOUT_MS);
                    });
                })
                .then(function () {
                    if (stopped || pc !== localPc || !localPc.localDescription) {
                        return null;
                    }
                    return window.fetch(basePath + 'webrtc/' + cameraId + '/offer/', {
                        method: 'POST',
                        credentials: 'same-origin',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({
                            type: 'offer',
                            sdp: localPc.localDescription.sdp
                        })
                    });
                })
                .then(function (response) {
                    if (!response || stopped || pc !== localPc) {
                        return null;
                    }
                    return response.json().then(function (data) {
                        if (!response.ok || !data || data.error || !data.sdp) {
                            throw new Error((data && data.error) || ('HTTP ' + response.status));
                        }
                        return data;
                    });
                })
                .then(function (answer) {
                    if (!answer || stopped || pc !== localPc) {
                        return;
                    }
                    return localPc.setRemoteDescription({
                        type: 'answer',
                        sdp: answer.sdp
                    });
                })
                .catch(function (err) {
                    if (!stopped && pc === localPc) {
                        triggerFallback(err && err.message ? err.message : 'WebRTC signaling error');
                    }
                });
        }

        function stop() {
            stopped = true;
            active = false;
            hasAudio = false;
            clearTimers();
            closePeer();
            if (videoEl) {
                videoEl.removeEventListener('loadedmetadata', onVideoMetadata);
                videoEl.removeEventListener('resize', onVideoMetadata);
                videoEl.removeEventListener('playing', onVideoPlaying);
            }
        }

        function toggleMute() {
            if (!videoEl) {
                return true;
            }
            videoEl.muted = !videoEl.muted;
            var p = videoEl.play();
            if (p && typeof p.catch === 'function') {
                p.catch(function () {});
            }
            notifyAudio();
            return videoEl.muted;
        }

        var controller = {
            start: function () {
                stopped = false;
                connect();
            },
            stop: stop,
            toggleMute: toggleMute,
            isMuted: function () {
                return videoEl ? Boolean(videoEl.muted) : true;
            },
            isActive: function () {
                return active;
            },
            hasAudio: function () {
                return hasAudio;
            }
        };

        frameEl._webrtc = controller;
        return controller;
    }

    function detachAll(containerEl) {
        if (!containerEl) {
            return;
        }
        var frames = containerEl.querySelectorAll('div.camera-frame');
        for (var i = 0; i < frames.length; i++) {
            if (frames[i]._webrtc) {
                frames[i]._webrtc.stop();
                frames[i]._webrtc = null;
            }
        }
    }

    window.MotionEyeWebRTC = {
        create: createSession,
        detachAll: detachAll
    };
})();
