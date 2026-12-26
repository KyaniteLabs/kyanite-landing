/* PostHog Analytics - PuenteWorks + Kyanite Labs */
(function () {
  var PH_PROXY = "https://puenteworks.com/ph";
  var PH_KEY = "phc_xCWVuCx8TVyi3YUzfVNX8BwznXbSvN9jesgEMkNs7Bde";
  var PH_HOST = PH_PROXY;
  var _phIsBot = /bot|crawl|spider|headless|playwright|puppeteer|selenium|phantom/i.test(navigator.userAgent)
    || navigator.webdriver
    || /^(localhost|127\.0\.0\.1|\[::1\])$/.test(window.location.hostname);

  if (_phIsBot) return;

  function bootPostHog() {
    var phFailed = false;
    var phReadyAttempts = 0;
    !function(t,e){var o,n,p,r;e.__SV||(window.posthog&&window.posthog.__loaded)||(window.posthog=e,e._i=[],e.init=function(i,s,a){function g(t,e){var o=e.split(".");2==o.length&&(t=t[o[0]],e=o[1]),t[e]=function(){t.push([e].concat(Array.prototype.slice.call(arguments,0)))}}(p=t.createElement("script")).type="text/javascript",p.crossOrigin="anonymous",p.async=!0,p.onerror=function(){phFailed=!0;},p.src=s.api_host+"/static/array.js",(r=t.getElementsByTagName("script")[0]).parentNode.insertBefore(p,r);var u=e;for(void 0!==a?u=e[a]=[]:a="posthog",u.people=u.people||[],u.toString=function(t){var e="posthog";return"posthog"!==a&&(e+="."+a),t||(e+=" (stub)"),e},u.people.toString=function(){return u.toString(1)+".people (stub)"},o="capture calculateEventProperties register register_once register_for_session unregister unregister_for_session ws getFeatureFlag getFeatureFlagPayload getFeatureFlagResult isFeatureEnabled reloadFeatureFlags updateFlags updateEarlyAccessFeatureEnrollment getEarlyAccessFeatures on onFeatureFlags onSurveysLoaded onSessionId getSurveys getActiveMatchingSurveys renderSurvey displaySurvey cancelPendingSurvey canRenderSurvey canRenderSurveyAsync identify setPersonProperties group resetGroups setPersonPropertiesForFlags resetPersonPropertiesForFlags setGroupPropertiesForFlags reset get_distinct_id getGroups get_session_id get_session_replay_url alias set_config startSessionRecording stopSessionRecording sessionRecordingStarted captureException startExceptionAutocapture stopExceptionAutocapture loadToolbar get_property getSessionProperty bs ps createPersonProfile setInternalOrTestUser ys es $s opt_in_capturing opt_out_capturing has_opted_in_capturing has_opted_out_capturing get_explicit_consent_status is_capturing clear_opt_in_out_capturing cs debug M gs getPageViewId captureTraceFeedback captureTraceMetric Qr".split(" "),n=0;n<o.length;n++)g(u,o[n]);e._i.push([i,s,a])},e.__SV=1)}(document,window.posthog||[]);
    posthog.init(PH_KEY, { api_host: PH_PROXY, persistence: "localStorage+cookie", session_replay: true, capture_pageview: false, capture_pageleave: false });

    function phSend(ev, props, opts) {
      var id = posthog.get_distinct_id && posthog.get_distinct_id();
      if (!id) return;
      var data = {
        api_key: PH_KEY,
        event: ev,
        properties: Object.assign({
          distinct_id: id,
          $session_id: posthog.get_session_id && posthog.get_session_id(),
          $current_url: window.location.href,
          $pathname: window.location.pathname,
          $host: window.location.host,
          $referrer: document.referrer
        }, props)
      };
      var body = JSON.stringify(data);
      var url = PH_HOST + "/e/";
      try {
        if (opts && opts.beacon && navigator.sendBeacon) {
          if (navigator.sendBeacon(url, new Blob([body], { type: "application/json" }))) return;
        }
        if (opts && opts.keepalive && window.fetch) {
          fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: body, keepalive: true });
          return;
        }
        var xhr = new XMLHttpRequest();
        xhr.open("POST", url);
        xhr.setRequestHeader("Content-Type", "application/json");
        xhr.send(body);
      } catch (e) {}
    }

    function phReady() {
      if (phFailed) return;
      if (posthog.get_distinct_id && posthog.get_distinct_id()) {
        phSend("$pageview");
      } else if (++phReadyAttempts <= 25) {
        setTimeout(phReady, 200);
      }
    }

    var maxScroll = 0;
    var scrollTimer;
    function phTrackScroll() {
      var height = document.documentElement.scrollHeight - window.innerHeight;
      var pct = height > 0 ? Math.round((window.scrollY / height) * 100) : 0;
      if (pct > maxScroll) maxScroll = pct;
    }
    function phSendScroll(opts) {
      if (maxScroll > 0) phSend("$scroll_depth", { scroll_percentage: maxScroll, scroll_direction: "down" }, opts);
    }

    phReady();
    window.addEventListener("beforeunload", function () {
      phSend("$pageleave", {}, { beacon: true, keepalive: true });
      phSendScroll({ beacon: true, keepalive: true });
    });
    document.addEventListener("click", function (e) {
      var el = e.target.closest("[data-analytics-event]");
      if (!el) return;
      var name = el.getAttribute("data-analytics-event");
      if (!name) return;
      var props = {
        brand_surface: el.getAttribute("data-brand-surface") || "unknown",
        language: el.getAttribute("data-language") || document.documentElement.lang || "unknown",
        cta_location: el.getAttribute("data-cta-location") || "unknown",
        offer_path: el.getAttribute("data-offer-path") || null,
        link_url: el.href || null,
        link_text: (el.textContent || "").trim().substring(0, 200),
        page_path: window.location.pathname
      };
      Object.keys(props).forEach(function (key) {
        if (props[key] === null) delete props[key];
      });
      phSend(name, props);
    }, { passive: true });
    window.addEventListener("scroll", phTrackScroll, { passive: true });
    window.addEventListener("scrollend", function () {
      clearTimeout(scrollTimer);
      scrollTimer = setTimeout(phSendScroll, 2000);
    }, { passive: true });
  }

  if (document.readyState === "complete") {
    setTimeout(bootPostHog, 0);
  } else {
    window.addEventListener("load", function () {
      setTimeout(bootPostHog, 0);
    }, { once: true });
  }
})();
