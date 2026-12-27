/*
 * Renders a Panel document delivered in a tool result as a static MCP App View.
 *
 * The shell is shared by every Panel tool on a server and cached by the host,
 * so the document arrives with the tool result: inline in
 * `_meta.panel.document`, or as a handle the View exchanges for the document
 * through the app-only document tool when it was too large to inline.
 *
 * Runs after the bridge (mcp_bridge.js), BokehJS and Panel are loaded.
 */
(function() {
  "use strict";

  var bridge = window.__panelMCP__;
  var config = window.__panelMCPStatic__ || {};
  var stylesheets = config.stylesheets || {};
  var root = document.getElementById("pn-mcp-root");
  var overlay = document.getElementById("pn-mcp-overlay");
  var message = document.getElementById("pn-mcp-message");

  var current = null;
  var renderedTheme = null;
  var views = [];
  var loadedResources = {};
  var rendering = Promise.resolve();

  var EXPIRED = "This view has expired, re-run the tool to see it again.";

  function setState(state, text) {
    document.documentElement.setAttribute("data-pn-mcp-state", state);
    overlay.classList.remove("pn-mcp-error", "pn-mcp-expired");
    if (state === "rendered") {
      overlay.hidden = true;
      return;
    }
    overlay.hidden = false;
    if (state === "error" || state === "expired") {
      overlay.classList.add("pn-mcp-error");
      if (state === "expired") {
        overlay.classList.add("pn-mcp-expired");
      }
    }
    message.textContent = text;
  }

  setState("waiting", "Loading…");

  if (!bridge) {
    setState("error", "This view can only be displayed inside an MCP host.");
    return;
  }

  /* -------------------------------------------------------------------- */
  /* Decoding                                                             */
  /* -------------------------------------------------------------------- */

  function decode(doc) {
    if (!doc) {
      return Promise.reject(new Error("The tool result carries no document."));
    }
    if (doc.encoding === "json") {
      return Promise.resolve(doc.data);
    }
    if (doc.encoding === "gzip+base64") {
      if (typeof DecompressionStream === "undefined") {
        return Promise.reject(new Error("This browser cannot decompress the document."));
      }
      var binary = atob(doc.data);
      var bytes = new Uint8Array(binary.length);
      for (var i = 0; i < binary.length; i++) {
        bytes[i] = binary.charCodeAt(i);
      }
      var stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
      return new Response(stream).text().then(JSON.parse);
    }
    return Promise.reject(new Error("Unknown document encoding: " + doc.encoding));
  }

  /* -------------------------------------------------------------------- */
  /* Theming                                                              */
  /* -------------------------------------------------------------------- */

  function hostTheme() {
    var theme = bridge.hostContext && bridge.hostContext.theme;
    if (theme === "dark" || theme === "light") {
      return theme;
    }
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  function resolveTheme(payload) {
    if (payload.theme === "dark") {
      return "dark";
    }
    if (payload.theme === "default") {
      return "light";
    }
    return hostTheme();
  }

  function cssVariable(css, name) {
    var match = new RegExp(name.replace(/[-]/g, "\\-") + "\\s*:\\s*([^;]+);").exec(css);
    return match ? match[1].trim() : null;
  }

  // Lets Panel's own background and text colors follow the host, so a dark
  // host never shows light boxes; falls back to the theme's values.
  function hostOverrides(css) {
    var mapping = [
      ["--panel-background-color", "--color-background-primary"],
      ["--panel-on-background-color", "--color-text-primary"]
    ];
    var decls = [];
    for (var i = 0; i < mapping.length; i++) {
      var fallback = cssVariable(css, mapping[i][0]);
      if (fallback) {
        decls.push(mapping[i][0] + ": var(" + mapping[i][1] + ", " + fallback + ");");
      }
    }
    return decls.length ? "\n:host, :root {\n  " + decls.join("\n  ") + "\n}\n" : "";
  }

  function stylesheetKey(url) {
    var path = url.split("?")[0];
    var match = /\/dist\/(.+)$/.exec(path) || /^static\/extensions\/panel\/(.+)$/.exec(path);
    return match ? match[1] : null;
  }

  function isThemeSheet(key) {
    return key.indexOf("bundled/theme/") === 0;
  }

  // Mirrors _dark_variant in mcp_static.py.
  function darkKey(key) {
    if (isThemeSheet(key)) {
      return key.replace(/(^|\/|_)default\.css$/, "$1dark.css");
    }
    return key.replace(/\/tabulator(_simple)?\.min\.css$/, "/tabulator_midnight.min.css");
  }

  function walk(obj, fn) {
    if (Array.isArray(obj)) {
      for (var i = 0; i < obj.length; i++) {
        walk(obj[i], fn);
      }
    } else if (obj && typeof obj === "object") {
      if (obj.type === "object" && typeof obj.name === "string") {
        fn(obj);
      }
      for (var key in obj) {
        if (Object.prototype.hasOwnProperty.call(obj, key)) {
          walk(obj[key], fn);
        }
      }
    }
  }

  // Panel components reference their stylesheets by URL, which the View's
  // CSP may not allow; the shell carries them, so swap in inline copies and
  // pick the dark variant of the theme when the host is dark.
  function patchStylesheets(doc, theme, follow) {
    // The Material design themes Tabulator through the MUI palette, which
    // follows the host already; its dark stylesheet would fight that.
    var materialTables = false;
    walk(doc, function(obj) {
      var url = obj.attributes && obj.attributes.url;
      if (typeof url === "string" && stylesheetKey(url) === "css/tabulator_mui.css") {
        materialTables = true;
      }
    });
    walk(doc, function(obj) {
      if (obj.name !== "ImportedStyleSheet" || !obj.attributes || typeof obj.attributes.url !== "string") {
        return;
      }
      var url = obj.attributes.url;
      var key = stylesheetKey(url);
      if (key == null) {
        return;
      }
      if (follow && theme === "dark" && !(materialTables && !isThemeSheet(key))) {
        var dark = darkKey(key);
        if (dark !== key) {
          if (stylesheets[dark] == null) {
            obj.attributes.url = url.split("?")[0].replace(key, dark);
          }
          key = dark;
        }
      }
      var css = stylesheets[key];
      if (css == null) {
        return;
      }
      if (follow && isThemeSheet(key)) {
        css += hostOverrides(css);
      }
      obj.name = "InlineStyleSheet";
      obj.attributes = {css: css};
    });
  }

  // Resolves the host's style variables to concrete values. Canvas drawn
  // Bokeh plots cannot use CSS variables, and the host's colors are
  // light-dark() pairs that only resolve against the current color scheme.
  function hostStyle() {
    var root = getComputedStyle(document.documentElement);
    var probe = document.createElement("div");
    probe.style.position = "absolute";
    probe.style.visibility = "hidden";
    document.body.appendChild(probe);
    function color(name, fallback) {
      probe.style.color = "";
      probe.style.color = "var(" + name + ", " + fallback + ")";
      return getComputedStyle(probe).color;
    }
    function value(name, fallback) {
      return root.getPropertyValue(name).trim() || fallback;
    }
    var style = {
      background: color("--color-background-primary", "Canvas"),
      text: color("--color-text-primary", "CanvasText"),
      textSecondary: color("--color-text-secondary", "GrayText"),
      textTertiary: color("--color-text-tertiary", "GrayText"),
      border: color("--color-border-secondary", "rgba(128, 128, 128, 0.35)"),
      borderSubtle: color("--color-border-tertiary", "rgba(128, 128, 128, 0.18)"),
      font: value("--font-sans", "system-ui, sans-serif"),
      textXs: value("--font-text-xs-size", "12px"),
      textSm: value("--font-text-sm-size", "14px"),
      headingMd: value("--font-heading-md-size", "15px"),
      radius: value("--border-radius-md", "8px")
    };
    probe.remove();
    return style;
  }

  function hostBokehAttrs(style) {
    var font = style.font;
    return {
      Plot: {
        background_fill_alpha: 0,
        border_fill_alpha: 0,
        outline_line_color: null,
        // An inner, auto-hiding toolbar takes no room next to the plot.
        toolbar_inner: true
      },
      Toolbar: {
        logo: null,
        autohide: true
      },
      Grid: {
        grid_line_color: style.borderSubtle,
        grid_line_alpha: 1
      },
      Axis: {
        axis_line_color: style.border,
        major_tick_line_color: style.border,
        minor_tick_line_alpha: 0,
        major_tick_out: 4,
        major_tick_in: 0,
        major_label_text_color: style.textSecondary,
        major_label_text_font: font,
        major_label_text_font_size: style.textXs,
        axis_label_text_color: style.textSecondary,
        axis_label_text_font: font,
        axis_label_text_font_size: style.textXs,
        axis_label_text_font_style: "normal",
        axis_label_standoff: 8
      },
      Title: {
        text_color: style.text,
        text_font: font,
        text_font_size: style.headingMd,
        text_font_style: "bold"
      },
      Legend: {
        background_fill_color: style.background,
        background_fill_alpha: 0.85,
        border_line_alpha: 0,
        label_text_color: style.textSecondary,
        label_text_font: font,
        label_text_font_size: style.textXs,
        title_text_color: style.text,
        title_text_font: font,
        title_text_font_size: style.textXs
      },
      BaseColorBar: {
        background_fill_alpha: 0,
        bar_line_alpha: 0,
        major_tick_line_alpha: 0,
        major_label_text_color: style.textSecondary,
        major_label_text_font: font,
        major_label_text_font_size: style.textXs,
        title_text_color: style.text,
        title_text_font: font,
        title_text_font_size: style.textXs
      }
    };
  }

  // Bokeh applies themes as property defaults when models are created, so a
  // theme installed before embedding styles everything the document leaves
  // at its default (the server serializes without a Bokeh theme), while
  // anything set explicitly in Python is kept.
  function bokehTheme(theme, follow, style) {
    var attrs = {};
    var themes = config.bokehThemes || {};
    if (follow) {
      attrs = hostBokehAttrs(style);
    } else if (theme === "dark" && themes.dark) {
      attrs = themes.dark;
    }
    return {
      get: function(obj, attr) {
        var cls = typeof obj === "function" ? obj : obj.constructor;
        while (cls && cls !== Function.prototype) {
          var values = attrs[cls.__qualified__];
          if (values && Object.prototype.hasOwnProperty.call(values, attr)) {
            return values[attr];
          }
          cls = Object.getPrototypeOf(cls);
        }
        return undefined;
      }
    };
  }

  /* -------------------------------------------------------------------- */
  /* Material UI (pn.ui) components                                       */
  /* -------------------------------------------------------------------- */

  function materialThemeConfig(style, theme) {
    return {
      palette: {
        mode: theme,
        background: {default: style.background, paper: style.background},
        text: {primary: style.text, secondary: style.textSecondary, disabled: style.textTertiary},
        divider: style.borderSubtle
      },
      typography: {fontFamily: style.font},
      shape: {borderRadius: parseFloat(style.radius) || 8}
    };
  }

  // Material UI components carry their theme on their data model, so set the
  // host's mode and colors there before embedding; a theme_config set in
  // Python wins and only the mode follows the host.
  function patchMaterial(doc, theme, follow, style) {
    var dataIds = {};
    walk(doc, function(obj) {
      var attrs = obj.attributes || {};
      if (typeof attrs.esm === "string" && attrs.esm.indexOf("panel-material-ui") >= 0 && attrs.data) {
        dataIds[attrs.data.id] = true;
      }
    });
    var themeConfig = follow ? materialThemeConfig(style, theme) : null;
    walk(doc, function(obj) {
      if (!dataIds[obj.id]) {
        return;
      }
      obj.attributes = obj.attributes || {};
      obj.attributes.dark_theme = theme === "dark";
      var current = obj.attributes.theme_config;
      var empty = current == null || (current.type === "map" && !(current.entries || []).length);
      if (themeConfig && empty) {
        obj.attributes.theme_config = themeConfig;
      }
    });
  }

  function useBokehTheme(theme) {
    try {
      window.Bokeh.require("core/properties").use_theme(theme);
    } catch (e) {
      console.warn("panel-mcp: could not apply the Bokeh theme", e);
    }
  }

  /* -------------------------------------------------------------------- */
  /* Resources missing from the shell                                     */
  /* -------------------------------------------------------------------- */

  function loadResources(resources) {
    if (!resources) {
      return Promise.resolve();
    }
    var css = resources.css || [];
    for (var i = 0; i < css.length; i++) {
      var id = "css:" + css[i][1].slice(0, 200);
      if (loadedResources[id]) {
        continue;
      }
      loadedResources[id] = true;
      var el;
      if (css[i][0] === "raw") {
        el = document.createElement("style");
        el.textContent = css[i][1];
      } else {
        el = document.createElement("link");
        el.rel = "stylesheet";
        el.href = css[i][1];
      }
      document.head.appendChild(el);
    }
    var chain = Promise.resolve();
    (resources.js || []).forEach(function(entry) {
      var key = "js:" + entry[1].slice(0, 200);
      if (loadedResources[key]) {
        return;
      }
      loadedResources[key] = true;
      chain = chain.then(function() {
        return new Promise(function(resolve) {
          var script = document.createElement("script");
          if (entry[0] === "raw") {
            script.textContent = entry[1];
            document.head.appendChild(script);
            resolve();
            return;
          }
          if (entry[0] === "module") {
            script.type = "module";
          }
          script.src = entry[1];
          script.onload = script.onerror = function() { resolve(); };
          document.head.appendChild(script);
        });
      });
    });
    return chain;
  }

  /* -------------------------------------------------------------------- */
  /* Rendering                                                            */
  /* -------------------------------------------------------------------- */

  function clear() {
    for (var i = 0; i < views.length; i++) {
      try {
        var manager = views[i];
        var roots = manager && manager.roots ? manager.roots : [];
        for (var j = 0; j < roots.length; j++) {
          roots[j].remove();
        }
      } catch (e) {
        console.warn("panel-mcp: failed to remove view", e);
      }
    }
    views = [];
    root.innerHTML = "";
  }

  function applySizing(payload) {
    var fixed = document.documentElement.classList.contains("pn-mcp-fixed-height");
    root.style.height = !fixed && payload && payload.height ? payload.height + "px" : "";
  }

  function syncContainer() {
    var dims = bridge.hostContext && bridge.hostContext.containerDimensions;
    var fixed = !!(dims && dims.height != null);
    document.documentElement.classList.toggle("pn-mcp-fixed-height", fixed);
    applySizing(current);
  }

  function render(payload) {
    rendering = rendering.then(function() {
      return renderNow(payload);
    }).catch(function(err) {
      console.error("panel-mcp: rendering failed", err);
      setState("error", "The view could not be rendered: " + ((err && err.message) || err));
    });
    return rendering;
  }

  async function renderNow(payload) {
    await loadResources(payload.resources);
    clear();
    current = payload;
    link.hidden = !payload.link;
    if (payload.link) link.textContent = "Open in " + payload.link.label;
    const theme = renderedTheme = resolveTheme(payload);
    const follow = payload.theme === "auto";
    syncContainer();
    const doc = structuredClone(payload.doc);
    document.documentElement.dataset.theme = theme;
    const style = hostStyle();
    patchStylesheets(doc, theme, follow);
    patchMaterial(doc, theme, follow, style);

    const roots = {};
    for (const id of payload.roots) {
      const el = document.createElement("div");
      el.id = "pn-mcp-root-" + id;
      root.appendChild(el);
      roots[id] = el.id;
    }
    // VegaPlot starts an asynchronous embed that Bokeh doesn't await.
    const embed = window.vegaEmbed;
    const plots = [];
    if (embed) {
      window.vegaEmbed = (el, spec, options) => {
        if (follow && !options.theme) {
          const labels = {labelColor: style.text, titleColor: style.text};
          options.config = {
            background: "transparent", axis: labels, legend: labels,
            header: labels, title: {color: style.text}, text: {color: style.text}
          };
        }
        const plot = embed(el, spec, options);
        plots.push(plot);
        return plot;
      };
    }
    useBokehTheme(bokehTheme(theme, follow, style));
    try {
      views = await Bokeh.embed.embed_items({snapshot: doc}, [
        {docid: "snapshot", roots, root_ids: payload.roots}
      ]);
      await Promise.all(plots);
    } finally {
      if (embed) window.vegaEmbed = embed;
      useBokehTheme(null);
    }
    setState("rendered");
    syncFullscreenButton();
    window.dispatchEvent(new Event("pn-mcp-rendered"));
  }

  const link = document.getElementById("pn-mcp-link");
  link.onclick = async () => {
    try {
      const response = await bridge.request("ui/open-link", {url: current.link.url});
      if (response.isError) throw new Error("Link refused");
    } catch {
      link.textContent = "Could not open " + current.link.label;
    }
  };

  function fetchDocument(meta) {
    setState("loading", "Loading…");
    return bridge.request("tools/call", {
      name: meta.tool || "panel_document",
      arguments: {handle: meta.handle}
    }).then(function(result) {
      var fetched = result && result._meta && result._meta.panel;
      if (!fetched || fetched.expired || !fetched.document) {
        setState("expired", EXPIRED);
        return null;
      }
      return decode(fetched.document);
    }, function(err) {
      console.warn("panel-mcp: fetching the document failed", err);
      setState("expired", EXPIRED);
      return null;
    });
  }

  function textOf(result) {
    var content = (result && result.content) || [];
    for (var i = 0; i < content.length; i++) {
      if (content[i] && content[i].type === "text") {
        return content[i].text;
      }
    }
    return "";
  }

  function handleResult(result) {
    if (result && result.isError) {
      setState("error", textOf(result) || "The tool call failed.");
      return;
    }
    var meta = result && result._meta && result._meta.panel;
    if (!meta) {
      setState("error", "The tool result does not contain a Panel document.");
      return;
    }
    var pending = meta.document ? decode(meta.document) : meta.handle ? fetchDocument(meta) : null;
    if (pending == null) {
      setState("expired", EXPIRED);
      return;
    }
    pending.then(function(payload) {
      if (payload) {
        return render(payload);
      }
    }, function(err) {
      setState("error", "The view could not be loaded: " + ((err && err.message) || err));
    });
  }

  /* -------------------------------------------------------------------- */
  /* Fullscreen toggle                                                    */
  /* -------------------------------------------------------------------- */

  var fullscreenButton = document.getElementById("pn-mcp-fullscreen");
  var ICONS = {
    fullscreen: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5">' +
      '<path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4"/></svg>',
    inline: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5">' +
      '<path d="M6 2v4H2M14 6h-4V2M10 14v-4h4M2 10h4v4"/></svg>'
  };

  function syncFullscreenButton() {
    var context = bridge.hostContext || {};
    var modes = context.availableDisplayModes || (bridge.hostCapabilities || {}).availableDisplayModes || [];
    if (modes.indexOf("fullscreen") < 0 || !current) {
      fullscreenButton.hidden = true;
      return;
    }
    var target = context.displayMode === "fullscreen" ? "inline" : "fullscreen";
    var label = target === "fullscreen" ? "Enter fullscreen" : "Exit fullscreen";
    fullscreenButton.hidden = false;
    fullscreenButton.setAttribute("data-target", target);
    fullscreenButton.setAttribute("aria-label", label);
    fullscreenButton.title = label;
    fullscreenButton.innerHTML = ICONS[target];
  }

  fullscreenButton.addEventListener("click", function() {
    var target = fullscreenButton.getAttribute("data-target") || "fullscreen";
    bridge.request("ui/request-display-mode", {mode: target}).then(function(result) {
      // Hosts may not follow up with host-context-changed, so record the
      // mode they report having applied.
      var mode = (result && result.mode) || target;
      bridge.hostContext.displayMode = mode;
      syncFullscreenButton();
    }, function(err) {
      console.warn("panel-mcp: display mode request failed", err);
    });
  });

  function onNotification(method, params) {
    if (method === "ui/notifications/tool-result") {
      handleResult(params);
    } else if (method === "ui/notifications/tool-cancelled") {
      if (!current) {
        setState("error", "The tool call was cancelled.");
      }
    } else if (method === "ui/notifications/host-context-changed") {
      if (params && "containerDimensions" in params) {
        syncContainer();
      }
      syncFullscreenButton();
      if (current && params && "theme" in params && resolveTheme(current) !== renderedTheme) {
        render(current);
      }
    }
  }

  function onRequest(method) {
    if (method === "ui/resource-teardown") {
      return {};
    }
    if (method === "tools/list") {
      return {tools: []};
    }
    throw new Error("Method not found: " + method);
  }

  bridge.attach(onNotification, onRequest);
  bridge.ready.then(syncContainer, function() {
    if (!current) {
      setState("error", "Could not connect to the MCP host.");
    }
  });
})();
