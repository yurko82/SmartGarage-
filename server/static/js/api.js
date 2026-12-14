/**
 * Smart Garage - Unified Frontend API Client (api.js)
 * 
 * Єдиний модуль взаємодії веб-інтерфейсів (index.html та dashboard.html)
 * із серверним бекендом SmartGarage.
 * 
 * Забезпечує:
 * - Уніфіковані виклики REST API з автоматичною передачею CSRF-токенів та PIN-авторизації.
 * - Керування автентифікацією адміністратора (verify, logout, стан сесії).
 * - Методи для керування світлом, воротами, проектором, звуком, телеметрією та присутністю.
 */

(function (root, factory) {
    if (typeof define === 'function' && define.amd) {
        define([], factory);
    } else if (typeof module === 'object' && module.exports) {
        module.exports = factory();
    } else {
        root.GarageAPI = factory();
        root.SG_API = root.GarageAPI; // Аліас для сумісності
    }
}(typeof self !== 'undefined' ? self : this, function () {
    'use strict';

    const STORAGE_KEY_AUTH = 'sg_admin_auth';
    const STORAGE_KEY_CSRF = 'sg_csrf_token';

    /**
     * Отримання збереженого CSRF-токена
     */
    function getCsrfToken() {
        return sessionStorage.getItem(STORAGE_KEY_CSRF) || '';
    }

    /**
     * Збереження CSRF-токена
     */
    function setCsrfToken(token) {
        if (token) {
            sessionStorage.setItem(STORAGE_KEY_CSRF, token);
        } else {
            sessionStorage.removeItem(STORAGE_KEY_CSRF);
        }
    }

    /**
     * Базовий уніфікований метод виконання HTTP-запитів
     */
    async function request(endpoint, options = {}) {
        const method = (options.method || 'GET').toUpperCase();
        const headers = Object.assign({}, options.headers || {});

        const csrfToken = getCsrfToken();
        if (csrfToken && !headers['X-CSRF-Token']) {
            headers['X-CSRF-Token'] = csrfToken;
        }

        let body = options.body;
        if (body && typeof body === 'object' && !(body instanceof FormData) && !(body instanceof URLSearchParams)) {
            if (!headers['Content-Type']) {
                headers['Content-Type'] = 'application/json';
            }
            body = JSON.stringify(body);
        }

        const fetchOptions = {
            method: method,
            headers: headers,
            body: body,
            credentials: options.credentials || 'same-origin'
        };

        let response;
        try {
            response = await fetch(endpoint, fetchOptions);
        } catch (netErr) {
            const err = new Error('Помилка мережі: не вдалося встановити зв\'язок із сервером SmartGarage.');
            err.cause = netErr;
            window.dispatchEvent(new CustomEvent('sg:api-error', { detail: { endpoint, error: err } }));
            throw err;
        }

        let data = null;
        const contentType = response.headers.get('content-type') || '';
        if (contentType.includes('application/json')) {
            try {
                data = await response.json();
            } catch {
                data = null;
            }
        } else {
            data = await response.text();
        }

        if (data && data.csrf_token) {
            setCsrfToken(data.csrf_token);
        }

        if (!response.ok) {
            const errMsg = (data && (data.error || data.message || data.response))
                ? (data.error || data.message || data.response)
                : `Помилка сервера HTTP ${response.status} (${response.statusText})`;
            const httpErr = new Error(errMsg);
            httpErr.status = response.status;
            httpErr.data = data;

            if (response.status === 401 || response.status === 403) {
                sessionStorage.removeItem(STORAGE_KEY_AUTH);
                if (response.status === 401) {
                    setCsrfToken(null);
                }
                window.dispatchEvent(new CustomEvent('sg:auth-expired', { detail: { endpoint, status: response.status } }));
            }

            window.dispatchEvent(new CustomEvent('sg:api-error', { detail: { endpoint, error: httpErr } }));
            throw httpErr;
        }

        return data;
    }

    function _speakerTargetPayload(target) {
        if (!target) return {};
        const clean = String(target).trim();
        if (!clean) return {};
        if (clean.includes(':')) {
            return { mac: clean };
        }
        return { floor: clean, mac: clean };
    }

    // =========================================================================
    // ПІДСИСТЕМА АВТЕНТИФІКАЦІЇ (AUTH)
    // =========================================================================
    const auth = {
        isAuthenticated() {
            return sessionStorage.getItem(STORAGE_KEY_AUTH) === 'true';
        },

        async fetchCsrf() {
            try {
                const res = await request('/api/csrf', { method: 'GET' });
                if (res && res.csrf_token) {
                    setCsrfToken(res.csrf_token);
                }
                return res;
            } catch (e) {
                return null;
            }
        },

        async verifyPin(pin) {
            const cleanPin = (pin || '').trim();
            if (!cleanPin) {
                throw new Error('Введіть PIN-код');
            }

            const data = await request('/api/admin/verify', {
                method: 'POST',
                body: { pin: cleanPin }
            });

            if (data && data.authenticated) {
                sessionStorage.setItem(STORAGE_KEY_AUTH, 'true');
                if (data.csrf_token) {
                    setCsrfToken(data.csrf_token);
                }
                window.dispatchEvent(new CustomEvent('sg:auth-changed', { detail: { authenticated: true } }));
                return { success: true, message: 'Авторизація успішна' };
            } else {
                throw new Error((data && data.error) || 'Невірний PIN-код');
            }
        },

        async logout() {
            try {
                await request('/api/admin/logout', { method: 'POST' });
            } finally {
                sessionStorage.removeItem(STORAGE_KEY_AUTH);
                sessionStorage.removeItem(STORAGE_KEY_CSRF);
                window.dispatchEvent(new CustomEvent('sg:auth-changed', { detail: { authenticated: false } }));
            }
            return { success: true };
        }
    };

    // =========================================================================
    // ПІДСИСТЕМА КЕРУВАННЯ ПРИСТРОЯМИ ТА РЕЛЕ (DEVICES)
    // =========================================================================
    const devices = {
        async getState() {
            return await request('/api/garage/state');
        },

        async setLight(state) {
            return await request('/api/device/light/state', {
                method: 'POST',
                body: { state: Boolean(state) }
            });
        },

        async toggleLight() {
            return await request('/api/device/light/toggle', {
                method: 'POST',
                body: {}
            });
        },

        async toggleFan() {
            return await request('/api/device/fan/toggle', {
                method: 'POST',
                body: {}
            });
        },

        async setZoneLight(zone, action) {
            return await request('/api/device/zone/control', {
                method: 'POST',
                body: { zone: zone, action: action }
            });
        },

        async triggerDoor() {
            return await request('/api/device/door/toggle', {
                method: 'POST',
                body: {}
            });
        },

        async projectorControl(action, value = undefined) {
            if (action === 'mirror' || action === 'mirror_start' || action === 'mirror_stop') {
                const mirrorAction = action === 'mirror_start' ? 'start' : (action === 'mirror_stop' ? 'stop' : 'toggle');
                return await request('/api/projector/mirror', {
                    method: 'POST',
                    body: { action: mirrorAction }
                });
            }
            const payload = { action: action };
            if (value !== undefined) {
                payload.value = value;
            }
            return await request('/api/media/control', {
                method: 'POST',
                body: payload
            });
        },

        async getProjectorStatus() {
            return await request('/api/projector/status');
        }
    };

    // =========================================================================
    // ПІДСИСТЕМА АУДІО ТА МУЛЬТИМЕДІА (SPEAKER)
    // =========================================================================
    const speaker = {
        async getStatus() {
            return await request('/api/speaker/status');
        },

        async switchSpeaker(target) {
            return await request('/api/speaker/switch', {
                method: 'POST',
                body: _speakerTargetPayload(target)
            });
        },

        async setVolume(volume, target = null) {
            return await request('/api/speaker/volume', {
                method: 'POST',
                body: Object.assign({ value: Number(volume) }, _speakerTargetPayload(target))
            });
        },

        async control(action, position = undefined) {
            const payload = { action: action };
            if (position !== undefined) {
                payload.position = position;
            }
            return await request('/api/speaker/control', {
                method: 'POST',
                body: payload
            });
        },

        async seek(positionOrDelta, isDelta = false) {
            const payload = isDelta ? { delta: Number(positionOrDelta) } : { position: Number(positionOrDelta) };
            return await request('/api/speaker/seek', {
                method: 'POST',
                body: payload
            });
        },

        async playRadio(streamUrl, name, target = null) {
            return await request('/api/radio/play', {
                method: 'POST',
                body: Object.assign({ url: streamUrl, name: name }, _speakerTargetPayload(target))
            });
        },

        async connect(target = null) {
            return await request('/api/speaker/connect', {
                method: 'POST',
                body: _speakerTargetPayload(target)
            });
        },

        async disconnect() {
            return await request('/api/speaker/disconnect', {
                method: 'POST',
                body: {}
            });
        }
    };

    // =========================================================================
    // ПІДСИСТЕМА ТЕЛЕМЕТРІЇ ТА ПРИСУТНОСТІ (TELEMETRY)
    // =========================================================================
    const telemetry = {
        async getLatest() {
            return await request('/api/garage/state');
        },

        async getInverter(refresh = false) {
            const url = refresh ? '/api/inverter?refresh=1' : '/api/inverter';
            return await request(url);
        },

        async getHistory(limit = 100, floor = '', hours = 24) {
            const params = new URLSearchParams({
                limit: String(limit),
                hours: String(hours)
            });
            if (floor) {
                params.set('floor', floor);
            }
            return await request(`/api/telemetry/history?${params.toString()}`);
        },

        async getPresence() {
            return await request('/api/presence/status');
        },

        async triggerScan(duration = 15, onlyNew = true) {
            const params = new URLSearchParams({
                duration: String(duration),
                only_new: onlyNew ? 'true' : 'false'
            });
            return await request(`/api/presence/scan?${params.toString()}`, {
                method: 'POST'
            });
        }
    };

    // =========================================================================
    // ПІДСИСТЕМА 433 МГц ТА CC1101 (RF TRANSCEIVER)
    // =========================================================================
    const rf = {
        async getStatus() {
            return await request('/api/rf/status');
        },

        async triggerDiag() {
            return await request('/api/rf/diag', { method: 'POST' });
        },

        async startLearn(duration = 120) {
            return await request('/api/rf/learn/start', {
                method: 'POST',
                body: { duration: duration }
            });
        },

        async stopLearn() {
            return await request('/api/rf/learn/stop', { method: 'POST' });
        },

        async getLearnStatus() {
            return await request('/api/rf/learn/status');
        },

        async transmit(code, repeats = 10) {
            return await request('/api/rf/transmit', {
                method: 'POST',
                body: { code: code, repeats: repeats }
            });
        }
    };

    // =========================================================================
    // ПІДСИСТЕМА ШТАБУ СУББОТІВ (SQUAD HQ)
    // =========================================================================
    async function getSquadState() {
        return await request('/api/squad/state');
    }

    const squad = {
        getState: getSquadState
    };

    return {
        request: request,
        getCsrfToken: getCsrfToken,
        setCsrfToken: setCsrfToken,
        getSquadState: getSquadState,
        getInverter: telemetry.getInverter,
        auth: auth,
        devices: devices,
        speaker: speaker,
        telemetry: telemetry,
        rf: rf,
        squad: squad
    };
}));
