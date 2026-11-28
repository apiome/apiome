"""The field-usage recorder script — PFX-9.8 (#7326).

One small, dependency-free JavaScript module that notes which response fields a consumer's code
reads and reports them to the hosted mock (``POST …/__capture__/field-usage``), so a pact
generated with *Only what was read* expects only those fields. It ships in two places, from this
one source:

* the mock serves it as the **browser recorder** at ``/{t}/{p}/{v}/__capture__/recorder.js``
  (:mod:`apiome_mock.field_usage_routes`) — a ``<script>`` tag with ``data-capture`` wraps
  ``window.fetch`` for calls to that mock;
* the SDK's npm package carries it as ``fieldUsage.js`` with typings (``fieldUsage.d.ts``), the
  **opt-in hook** of the generated client (:mod:`app.sdk_distribution`).

How reads are seen: a response's ``json()`` resolves to a ``Proxy`` that records the Pact path of
every primitive value the code reads (``$.lines[*].amount``; array indexes become ``[*]``).
Containers are not reported on their own — reading ``invoice.customer`` and passing it on does
not claim every field under it, but serialising it (``JSON.stringify``) reads each leaf and so
reports them. Only calls to the configured mock are wrapped; everything else passes through.

Reports are sent every ``flushMs`` (default 2 s), on ``flush()``, and when a page is hidden, as a
``text/plain`` body (no CORS pre-flight) with ``keepalive``. A report never fails or slows the
application: errors are swallowed.

Kept as a Python string so the mock image, which installs this package's modules but not its data
files, always has it.
"""

from __future__ import annotations

__all__ = ["RECORDER_JS", "RECORDER_TYPES", "RECORDER_VERSION"]

#: Bumped when the script's behaviour changes (sent as ``recorder`` in each report).
RECORDER_VERSION = "1.0.0"

RECORDER_JS = r"""/*! Apiome field-usage recorder 1.0.0 (PFX-9.8). Reports which response fields your code
 * reads to the Apiome hosted mock, so "Only what was read" pacts expect only those.
 *
 * Browser:  <script src="https://<mock>/<tenant>/<project>/<version>/__capture__/recorder.js"
 *                   data-capture="orders-ui@3.4.0"></script>
 * Code:     const usage = recordFieldUsage({ mockUrl, capture: 'orders-ui@3.4.0' });
 *           await usage.fetch(`${mockUrl}/invoices/42`).then((r) => r.json());
 *           await usage.flush();
 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module && module.exports) {
    module.exports = api;
  } else {
    root.apiomeFieldUsage = api;
    api.autoStart(root);
  }
})(typeof globalThis !== 'undefined' ? globalThis : typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var MAX_ITEMS = 200;
  var REPORT_PATH = '/__capture__/field-usage';
  var IDENTIFIER = /^[A-Za-z_][A-Za-z0-9_]*$/;

  function childPath(path, key) {
    if (IDENTIFIER.test(key)) return path + '.' + key;
    return path + "['" + String(key).replace(/\\/g, '\\\\').replace(/'/g, "\\'") + "']";
  }

  /** Wrap a parsed JSON value so every primitive read adds its Pact path to `reads`. */
  function track(value, path, reads) {
    if (value === null || typeof value !== 'object') return value;
    var isArray = Array.isArray(value);
    return new Proxy(value, {
      get: function (target, key, receiver) {
        if (typeof key === 'symbol') return Reflect.get(target, key, receiver);
        var own = Object.prototype.hasOwnProperty.call(target, key);
        if (!own || (isArray && !/^\d+$/.test(key))) return Reflect.get(target, key, receiver);
        var next = isArray ? path + '[*]' : childPath(path, key);
        var child = target[key];
        if (child === null || typeof child !== 'object') {
          reads.add(next);
          return child;
        }
        return track(child, next, reads);
      },
    });
  }

  function relativePath(url, base) {
    var pathname = new URL(url).pathname;
    var prefix = new URL(base).pathname.replace(/\/+$/, '');
    if (pathname.indexOf(prefix) !== 0) return null;
    var rest = pathname.slice(prefix.length) || '/';
    return rest.charAt(0) === '/' ? rest : '/' + rest;
  }

  function graphqlOf(body) {
    if (typeof body !== 'string') return null;
    try {
      var parsed = JSON.parse(body);
      if (parsed && typeof parsed.query === 'string') {
        var named = { query: parsed.query };
        if (parsed.operationName) named.operationName = parsed.operationName;
        return named;
      }
    } catch (ignored) {
      /* not JSON: not GraphQL */
    }
    return null;
  }

  /**
   * Start recording field usage for calls to one mock.
   * @param {{mockUrl: string, capture?: string, source?: string, flushMs?: number, fetch?: Function}} options
   * @returns {{fetch: Function, flush: Function, stop: Function, pending: Function}}
   */
  function recordFieldUsage(options) {
    if (!options || !options.mockUrl) throw new Error('recordFieldUsage needs mockUrl');
    var base = String(options.mockUrl).replace(/\/+$/, '');
    var baseFetch = options.fetch || (typeof fetch === 'function' ? fetch.bind(root()) : null);
    if (!baseFetch) throw new Error('recordFieldUsage needs a fetch implementation');
    var items = new Map();
    var timer = null;

    function itemFor(method, path, graphql) {
      var key = graphql ? 'graphql ' + graphql.query + ' ' + (graphql.operationName || '') : method + ' ' + path;
      var item = items.get(key);
      if (!item) {
        item = { graphql: graphql, method: method, path: path, reads: new Set(), sent: new Set(), dirty: false };
        items.set(key, item);
      }
      return item;
    }

    function wrapped(input, init) {
      var url = typeof input === 'string' ? input : input && input.url ? input.url : String(input);
      var absolute = new URL(url, base + '/').toString();
      var path = absolute.indexOf(base) === 0 ? relativePath(absolute, base) : null;
      var call = baseFetch(input, init);
      if (path === null) return call;
      var method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
      var graphql = graphqlOf(init && init.body);
      return call.then(function (response) {
        var json = response.json.bind(response);
        response.json = function () {
          return json().then(function (value) {
            var item = itemFor(method, path.split('?')[0], graphql);
            item.dirty = true;
            return track(value, '$', {
              add: function (read) {
                if (!item.sent.has(read) && !item.reads.has(read)) {
                  item.reads.add(read);
                }
              },
            });
          });
        };
        return response;
      });
    }

    function reportBody() {
      var reports = [];
      items.forEach(function (item) {
        if (!item.dirty || reports.length >= MAX_ITEMS) return;
        var read = Array.from(item.reads);
        var entry = item.graphql
          ? { graphql: item.graphql, read: read }
          : { method: item.method, path: item.path, read: read };
        reports.push(entry);
        read.forEach(function (path) {
          item.sent.add(path);
        });
        item.reads.clear();
        item.dirty = false;
      });
      if (!reports.length) return null;
      var body = { source: options.source || 'sdk', recorder: '1.0.0', reports: reports };
      if (options.capture) body.capture = options.capture;
      return JSON.stringify(body);
    }

    function flush() {
      var body = reportBody();
      if (!body) return Promise.resolve();
      return baseFetch(base + REPORT_PATH, {
        method: 'POST',
        headers: { 'content-type': 'text/plain' },
        body: body,
        keepalive: true,
      }).then(
        function () {},
        function () {}
      );
    }

    if (options.flushMs !== 0) {
      timer = setInterval(flush, options.flushMs || 2000);
      if (timer && typeof timer.unref === 'function') timer.unref();
    }

    return {
      fetch: wrapped,
      flush: flush,
      pending: function () {
        var count = 0;
        items.forEach(function (item) {
          if (item.dirty) count += 1;
        });
        return count;
      },
      stop: function () {
        if (timer) clearInterval(timer);
        timer = null;
        return flush();
      },
    };
  }

  function root() {
    return typeof globalThis !== 'undefined' ? globalThis : self;
  }

  /** In a browser, start from the <script data-capture> tag that loaded this file. */
  function autoStart(scope) {
    var doc = scope && scope.document;
    var script = doc && doc.currentScript;
    if (!script || !script.getAttribute('data-capture')) return;
    var src = script.getAttribute('src') || '';
    var mockUrl =
      script.getAttribute('data-mock') ||
      new URL(src, doc.baseURI).toString().replace(/\/__capture__\/recorder\.js.*$/, '');
    var capture = script.getAttribute('data-capture');
    var recorder = recordFieldUsage({ mockUrl: mockUrl, capture: capture, source: 'browser' });
    scope.fetch = recorder.fetch;
    scope.apiomeFieldUsage.recorder = recorder;
    if (doc.addEventListener) {
      doc.addEventListener('visibilitychange', function () {
        if (doc.visibilityState === 'hidden') recorder.flush();
      });
    }
  }

  return { recordFieldUsage: recordFieldUsage, autoStart: autoStart, track: track };
});
"""

RECORDER_TYPES = """/** Apiome field-usage recorder (PFX-9.8): opt-in, reports which response fields your code reads. */
export interface FieldUsageOptions {
  /** The mock version's address: https://<mock>/<tenant>/<project>/<version> (or a capture URL). */
  mockUrl: string;
  /** The consumer and version, as in X-Mock-Capture: "orders-ui@3.4.0". Not needed with a capture URL. */
  capture?: string;
  /** Who reports: "sdk" (default), "browser" or "api". */
  source?: 'sdk' | 'browser' | 'api';
  /** How often reports are sent, in milliseconds (default 2000; 0 = only on flush/stop). */
  flushMs?: number;
  /** The fetch to wrap (default: the global fetch). */
  fetch?: typeof fetch;
}

export interface FieldUsageRecorder {
  /** Use instead of fetch for calls to the mock; response.json() is tracked. */
  fetch: typeof fetch;
  /** Send what was read since the last report. Never rejects. */
  flush(): Promise<void>;
  /** Stop the timer and send the last report. */
  stop(): Promise<void>;
  /** Operations with reads not yet reported. */
  pending(): number;
}

export function recordFieldUsage(options: FieldUsageOptions): FieldUsageRecorder;
"""
