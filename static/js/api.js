/*
 * JobEntry shared API layer.
 *
 * All frontend pages use this file to talk to the Django REST API.
 * It keeps JWT tokens in sessionStorage, adds the Authorization header,
 * refreshes an expired access token once, and provides small UI helpers.
 */

(function (global) {
    'use strict';

    var DEFAULT_BASE_URL = 'http://127.0.0.1:8000/api';

    var STORAGE_KEYS = {
        access: 'jobentry_access_token',
        refresh: 'jobentry_refresh_token',
        user: 'jobentry_user'
    };

    var ROLE_DASHBOARDS = {
        job_seeker: '/job-seeker-dashboard',
        recruiter: '/recruiter-dashboard',
        admin: '/admin-dashboard'
    };

    var ROLE_ALIASES = {
        seeker: 'job_seeker',
        jobseeker: 'job_seeker',
        'job seeker': 'job_seeker',
        candidate: 'job_seeker',
        employer: 'recruiter',
        administrator: 'admin'
    };

    var refreshPromise = null;

    function ApiError(message, status, data) {
        this.name = 'ApiError';
        this.message = message || 'The request could not be completed.';
        this.status = status || 0;
        this.data = data || null;
    }
    ApiError.prototype = Object.create(Error.prototype);
    ApiError.prototype.constructor = ApiError;

    function baseUrl() {
        var configured = global.JOBENTRY_API_BASE || DEFAULT_BASE_URL;
        return String(configured).replace(/\/+$/, '');
    }

    function endpoint(path) {
        if (/^https?:\/\//i.test(path)) {
            return path;
        }
        return baseUrl() + (String(path).indexOf('/') === 0 ? '' : '/') + path;
    }

    function buildUrl(path, params) {
        var url = endpoint(path);

        if (!params) {
            return url;
        }

        var query = new URLSearchParams();

        Object.keys(params).forEach(function (key) {
            var value = params[key];

            if (value === undefined || value === null || value === '') {
                return;
            }

            if (Array.isArray(value)) {
                value.forEach(function (item) {
                    query.append(key, item);
                });
            } else {
                query.append(key, value);
            }
        });

        var queryString = query.toString();
        if (queryString) {
            url += (url.indexOf('?') === -1 ? '?' : '&') + queryString;
        }

        return url;
    }

    function safeStorageGet(key) {
        try {
            return sessionStorage.getItem(key);
        } catch (error) {
            return null;
        }
    }

    function safeStorageSet(key, value) {
        try {
            sessionStorage.setItem(key, value);
        } catch (error) {
            /* Storage may be disabled; requests still work for this page. */
        }
    }

    function safeStorageRemove(key) {
        try {
            sessionStorage.removeItem(key);
        } catch (error) {
            /* Ignore storage errors. */
        }
    }

    function getAccessToken() {
        return safeStorageGet(STORAGE_KEYS.access);
    }

    function getRefreshToken() {
        return safeStorageGet(STORAGE_KEYS.refresh);
    }

    function getUser() {
        var raw = safeStorageGet(STORAGE_KEYS.user);
        if (!raw) {
            return null;
        }

        try {
            return JSON.parse(raw);
        } catch (error) {
            return null;
        }
    }

    function setAccessToken(token) {
        if (token) {
            safeStorageSet(STORAGE_KEYS.access, token);
        }
    }

    function setRefreshToken(token) {
        if (token) {
            safeStorageSet(STORAGE_KEYS.refresh, token);
        }
    }

    function setUser(user) {
        if (user) {
            safeStorageSet(STORAGE_KEYS.user, JSON.stringify(user));
        }
    }

    function clearSession() {
        safeStorageRemove(STORAGE_KEYS.access);
        safeStorageRemove(STORAGE_KEYS.refresh);
        safeStorageRemove(STORAGE_KEYS.user);
    }

    function setSession(access, refresh, user) {
        setAccessToken(access);
        setRefreshToken(refresh);
        setUser(user);
    }

    function normalizeRole(role) {
        var value = String(role || '').trim().toLowerCase().replace(/[\s-]+/g, '_');
        return ROLE_ALIASES[value] || value;
    }

    function hasRole(user, role) {
        if (!role) {
            return true;
        }

        var actual = normalizeRole(user && user.role);

        if (Array.isArray(role)) {
            return role.some(function (item) {
                return normalizeRole(item) === actual;
            });
        }

        return actual === normalizeRole(role);
    }

    function dashboardFor(user) {
        return ROLE_DASHBOARDS[normalizeRole(user && user.role)] || '/';
    }

    function loginUrl() {
        var path = global.location.pathname + global.location.search;
        return '/login?next=' + encodeURIComponent(path);
    }

    function redirectToLogin() {
        if (global.location.pathname !== '/login') {
            global.location.href = loginUrl();
        }
    }

    function getSafeNext() {
        var next = new URLSearchParams(global.location.search).get('next');
        return next && next.indexOf('/') === 0 && next.indexOf('//') !== 0 ? next : null;
    }

    function extractMessage(data, status) {
        if (!data) {
            return status === 0
                ? 'Unable to connect to the API. Check that the Django server is running.'
                : 'The request could not be completed. (' + status + ')';
        }

        if (typeof data === 'string') {
            return data;
        }

        if (data.detail) {
            return String(data.detail);
        }

        if (data.message) {
            return String(data.message);
        }

        if (data.non_field_errors && data.non_field_errors.length) {
            return String(data.non_field_errors[0]);
        }

        var keys = Object.keys(data);
        for (var i = 0; i < keys.length; i += 1) {
            var value = data[keys[i]];

            if (Array.isArray(value) && value.length) {
                return keys[i] + ': ' + String(value[0]);
            }

            if (value && typeof value === 'object' && !Array.isArray(value)) {
                var nested = extractMessage(value, status);
                if (nested) {
                    return keys[i] + ': ' + nested;
                }
            }
        }

        return 'The request could not be completed. (' + status + ')';
    }

    function getErrorMessage(error) {
        if (error instanceof ApiError || (error && error.status !== undefined)) {
            return error.message;
        }

        return 'Unable to connect to the API. Check that the Django server is running.';
    }

    async function parseBody(response) {
        if (response.status === 204) {
            return null;
        }

        var text = await response.text();
        if (!text) {
            return null;
        }

        try {
            return JSON.parse(text);
        } catch (error) {
            return { detail: text };
        }
    }

    function requestHeaders(options) {
        var headers = new Headers();
        headers.set('Accept', 'application/json');

        if (options.headers) {
            Object.keys(options.headers).forEach(function (key) {
                headers.set(key, options.headers[key]);
            });
        }

        return headers;
    }

    function isFormData(body) {
        return typeof FormData !== 'undefined' && body instanceof FormData;
    }

    function canRefresh(path, options) {
        return !options.skipRefresh &&
            Boolean(getRefreshToken()) &&
            path.indexOf('/auth/token/refresh') === -1 &&
            path.indexOf('/auth/login') === -1 &&
            path.indexOf('/auth/register') === -1;
    }

    async function refreshAccessToken() {
        var refresh = getRefreshToken();

        if (!refresh) {
            throw new ApiError('Your session has expired. Please log in again.', 401, null);
        }

        if (!refreshPromise) {
            refreshPromise = (async function () {
                var response = await fetch(endpoint('/auth/token/refresh/'), {
                    method: 'POST',
                    headers: {
                        'Accept': 'application/json',
                        'Content-Type': 'application/json'
                    },
                    credentials: 'omit',
                    body: JSON.stringify({ refresh: refresh })
                });

                var data = await parseBody(response);

                if (!response.ok) {
                    throw new ApiError(extractMessage(data, response.status), response.status, data);
                }

                setAccessToken(data.access);
                if (data.refresh) {
                    setRefreshToken(data.refresh);
                }

                return data.access;
            })().then(function (token) {
                refreshPromise = null;
                return token;
            }).catch(function (error) {
                refreshPromise = null;
                throw error;
            });
        }

        return refreshPromise;
    }

    async function send(path, options, retry) {
        var method = options.method || 'GET';
        var url = buildUrl(path, options.params);
        var headers = requestHeaders(options);
        var body = options.body;

        if (options.auth !== false) {
            var token = getAccessToken();
            if (token) {
                headers.set('Authorization', 'Bearer ' + token);
            }
        }

        if (body !== undefined && body !== null && !isFormData(body)) {
            headers.set('Content-Type', 'application/json');
            body = JSON.stringify(body);
        }

        var response;

        try {
            response = await fetch(url, {
                method: method,
                headers: headers,
                credentials: 'omit',
                body: body
            });
        } catch (error) {
            throw new ApiError(
                'Unable to connect to the API. Check that the Django server is running.',
                0,
                null
            );
        }

        if (response.status === 401 && retry && canRefresh(path, options)) {
            try {
                await refreshAccessToken();
            } catch (error) {
                clearSession();
                redirectToLogin();
                throw new ApiError('Your session has expired. Please log in again.', 401, null);
            }

            return send(path, options, false);
        }

        return response;
    }

    async function request(path, options) {
        var opts = options || {};
        var response = await send(path, opts, true);
        var data = await parseBody(response);

        if (!response.ok) {
            throw new ApiError(extractMessage(data, response.status), response.status, data);
        }

        return data;
    }

    async function requestBlob(path, options) {
        var opts = options || {};
        var response = await send(path, opts, true);

        if (!response.ok) {
            var data = await parseBody(response);
            throw new ApiError(extractMessage(data, response.status), response.status, data);
        }

        return response.blob();
    }

    function requestWithMethod(method) {
        return function (path, body, options) {
            var opts = Object.assign({ method: method, body: body }, options || {});
            return request(path, opts);
        };
    }

    var api = {
        baseUrl: baseUrl,
        request: request,
        requestBlob: requestBlob,
        get: function (path, options) {
            return request(path, Object.assign({ method: 'GET' }, options || {}));
        },
        post: requestWithMethod('POST'),
        patch: requestWithMethod('PATCH'),
        put: requestWithMethod('PUT'),
        delete: requestWithMethod('DELETE'),
        ApiError: ApiError,
        getErrorMessage: getErrorMessage
    };

    async function login(email, password) {
        var data = await request('/auth/login/', {
            method: 'POST',
            auth: false,
            skipRefresh: true,
            body: { email: email, password: password }
        });

        setSession(data.access, data.refresh, data.user);
        return data.user || getUser();
    }

    async function register(payload) {
        var data = await request('/auth/register/', {
            method: 'POST',
            auth: false,
            skipRefresh: true,
            body: payload
        });

        setSession(data.access, data.refresh, data.user);
        return data.user || getUser();
    }

    async function logout() {
        var refresh = getRefreshToken();

        try {
            if (refresh) {
                await request('/auth/logout/', {
                    method: 'POST',
                    skipRefresh: true,
                    body: { refresh: refresh }
                });
            }
        } catch (error) {
            /* Always clear the local session, even if the API rejects logout. */
        }

        clearSession();
    }

    async function getCurrentUser() {
        var data = await request('/auth/me/');
        var user = data && data.user ? data.user : data;
        setUser(user);
        return user;
    }

    async function forgotPassword(email) {
        return request('/auth/forgot-password/', {
            method: 'POST',
            auth: false,
            skipRefresh: true,
            body: { email: email }
        });
    }

    async function resetPassword(payload) {
        return request('/auth/reset-password/', {
            method: 'POST',
            auth: false,
            skipRefresh: true,
            body: payload
        });
    }

    async function requireAuth(role) {
        if (!getAccessToken()) {
            redirectToLogin();
            return null;
        }

        try {
            var user = await getCurrentUser();

            if (role && !hasRole(user, role)) {
                global.location.href = dashboardFor(user);
                return null;
            }

            return user;
        } catch (error) {
            clearSession();
            redirectToLogin();
            return null;
        }
    }

    var auth = {
        login: login,
        register: register,
        logout: logout,
        forgotPassword: forgotPassword,
        resetPassword: resetPassword,
        me: getCurrentUser,
        require: requireAuth,
        getAccessToken: getAccessToken,
        getRefreshToken: getRefreshToken,
        getUser: getUser,
        setSession: setSession,
        setUser: setUser,
        clearSession: clearSession,
        dashboardFor: dashboardFor,
        hasRole: hasRole,
        normalizeRole: normalizeRole,
        redirectToLogin: redirectToLogin,
        loginUrl: loginUrl,
        getSafeNext: getSafeNext
    };

    function ensureMessage(form) {
        if (!form) {
            return null;
        }

        var message = form.querySelector('.api-message');

        if (!message) {
            message = document.createElement('div');
            message.className = 'api-message';
            message.setAttribute('role', 'status');
            message.style.cssText = 'display:none;margin-top:14px;padding:10px 12px;' +
                'border-radius:8px;font-size:13px;line-height:1.45;';

            var submit = form.querySelector('[type="submit"]');
            if (submit && submit.parentNode === form) {
                form.insertBefore(message, submit);
            } else {
                form.appendChild(message);
            }
        }

        return message;
    }

    function showMessage(container, text, type) {
        var form = container && container.tagName === 'FORM' ? container : null;
        var message = form ? ensureMessage(form) : container;

        if (!message) {
            return;
        }

        var kind = type || 'error';
        var background = '#e8f7f1';
        var colour = '#007a58';
        var border = '#c9eddf';

        if (kind === 'error') {
            background = '#fff1f0';
            colour = '#a12622';
            border = '#ffd6d3';
        } else if (kind === 'info') {
            background = '#eef6ff';
            colour = '#245b91';
            border = '#d5e7fb';
        }

        message.style.background = background;
        message.style.color = colour;
        message.style.border = '1px solid ' + border;
        message.textContent = text;
        message.style.display = 'block';
    }

    function clearMessage(container) {
        var message = container && container.tagName === 'FORM'
            ? container.querySelector('.api-message')
            : container;

        if (message) {
            message.textContent = '';
            message.style.display = 'none';
        }
    }

    function setLoading(button, loading, loadingText) {
        if (!button) {
            return;
        }

        if (loading) {
            if (button.dataset.originalText === undefined) {
                button.dataset.originalText = button.textContent.trim();
            }
            button.disabled = true;
            button.textContent = loadingText || 'Please wait...';
            return;
        }

        if (button.dataset.originalText !== undefined) {
            button.textContent = button.dataset.originalText;
            delete button.dataset.originalText;
        }
        button.disabled = false;
    }

    function escapeHtml(value) {
        return String(value === undefined || value === null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatMoney(value) {
        var number = Number(value || 0);
        return '₹' + number.toLocaleString('en-IN');
    }

    function formatDate(value, withTime) {
        if (!value) return '—';

        var date = new Date(value);
        if (isNaN(date.getTime())) return String(value);

        var options = { day: '2-digit', month: 'short', year: 'numeric' };
        if (withTime) {
            options.hour = '2-digit';
            options.minute = '2-digit';
        }

        return date.toLocaleDateString('en-GB', options);
    }

    function relativeTime(value) {
        if (!value) return '';

        var date = new Date(value);
        if (isNaN(date.getTime())) return String(value);

        var seconds = Math.floor((Date.now() - date.getTime()) / 1000);
        if (seconds < 60) return 'Just now';

        var minutes = Math.floor(seconds / 60);
        if (minutes < 60) return minutes + ' minute' + (minutes === 1 ? '' : 's') + ' ago';

        var hours = Math.floor(minutes / 60);
        if (hours < 24) return hours + ' hour' + (hours === 1 ? '' : 's') + ' ago';

        var days = Math.floor(hours / 24);
        if (days < 7) return days + ' day' + (days === 1 ? '' : 's') + ' ago';

        return formatDate(value);
    }

    function setText(id, text) {
        var element = document.getElementById(id);
        if (element) element.textContent = text === undefined || text === null ? '' : text;
    }

    function setList(id, values) {
        var element = document.getElementById(id);
        if (!element) return;

        element.innerHTML = '';
        (values || []).forEach(function (value) {
            var item = document.createElement('li');
            item.textContent = value;
            element.appendChild(item);
        });
    }

    var ui = {
        showMessage: showMessage,
        clearMessage: clearMessage,
        setLoading: setLoading,
        getSafeNext: getSafeNext,
        escapeHtml: escapeHtml,
        formatMoney: formatMoney,
        formatDate: formatDate,
        relativeTime: relativeTime,
        setText: setText,
        setList: setList
    };

    global.JobEntryAPI = api;
    global.JobEntryAuth = auth;
    global.JobEntryUI = ui;
})(window);
