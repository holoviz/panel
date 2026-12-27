(() => {
  "use strict";

  const bridge = window.__panelMCP__;
  const config = window.__panelMCPStatic__;
  const {stylesheets} = config;
  const root = document.getElementById("pn-mcp-root");
  const overlay = document.getElementById("pn-mcp-overlay");
  const message = document.getElementById("pn-mcp-message");
  const link = document.getElementById("pn-mcp-link");
  const loaded = new Set();
  let current, renderedTheme, linkTimer;
  let views = [];
  let rendering = Promise.resolve();

  function setState(state, text) {
    document.documentElement.dataset.pnMcpState = state;
    const failed = state === "error" || state === "expired";
    overlay.hidden = state === "rendered";
    overlay.setAttribute("role", failed ? "alert" : "status");
    overlay.classList.toggle("pn-mcp-error", failed);
    link.hidden = state !== "rendered" || !current?.link;
    if (text) message.textContent = text;
  }

  if (!bridge) {
    setState("error", "This view can only be displayed inside an MCP host.");
    return;
  }
  setState("waiting", "Loading…");

  async function decode(doc) {
    if (doc.encoding === "json") return doc.data;
    if (doc.encoding !== "gzip+base64") throw new Error("Unknown document encoding: " + doc.encoding);
    const bytes = Uint8Array.from(atob(doc.data), c => c.charCodeAt(0));
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
    return new Response(stream).json();
  }

  function resolveTheme(payload) {
    if (payload.theme !== "auto") return payload.theme === "dark" ? "dark" : "light";
    return bridge.hostContext.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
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

  function models(obj, result = []) {
    if (obj && typeof obj === "object") {
      if (obj.type === "object" && typeof obj.name === "string") result.push(obj);
      for (const child of Object.values(obj)) models(child, result);
    }
    return result;
  }

  function patchStylesheets(objects, theme, follow) {
    // Material tables already inherit the host palette.
    const sheets = objects.filter(o => o.name === "ImportedStyleSheet" && o.attributes?.url);
    const material = sheets.some(o => stylesheetKey(o.attributes.url) === "css/tabulator_mui.css");
    for (const obj of sheets) {
      const {url} = obj.attributes;
      let key = stylesheetKey(url);
      if (!key) continue;
      if (follow && theme === "dark" && (!material || isThemeSheet(key))) {
        const dark = darkKey(key);
        if (dark !== key && !stylesheets[dark]) obj.attributes.url = url.replace(key, dark);
        key = dark;
      }
      let css = stylesheets[key];
      if (css == null) continue;
      if (follow && isThemeSheet(key)) css += hostOverrides(css);
      obj.name = "InlineStyleSheet";
      obj.attributes = {css};
    }
  }

  // Canvas plots need concrete colors rather than light-dark() or CSS variables.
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

  // Property defaults leave colors set explicitly on the plot intact.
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

  function patchMaterial(objects, theme, follow, style) {
    const ids = new Set();
    for (const {attributes} of objects) {
      if (attributes?.data && typeof attributes.esm === "string" && attributes.esm.includes("panel-material-ui")) {
        ids.add(attributes.data.id);
      }
    }
    for (const obj of objects) {
      if (!ids.has(obj.id)) continue;
      const attrs = obj.attributes ??= {};
      attrs.dark_theme = theme === "dark";
      const config = attrs.theme_config;
      if (follow && (!config || (config.type === "map" && !config.entries?.length))) {
        attrs.theme_config = materialThemeConfig(style, theme);
      }
    }
  }

  async function loadResources({css = [], js = []} = {}) {
    for (const [kind, value] of css) {
      if (loaded.has(value)) continue;
      const el = document.createElement(kind === "raw" ? "style" : "link");
      if (kind === "raw") el.textContent = value;
      else Object.assign(el, {rel: "stylesheet", href: value});
      document.head.append(el);
      loaded.add(value);
    }
    for (const [kind, value] of js) {
      if (loaded.has(value)) continue;
      const script = document.createElement("script");
      if (kind === "raw") {
        script.textContent = value;
        document.head.append(script);
      } else {
        if (kind === "module") script.type = "module";
        script.src = value;
        await new Promise((resolve, reject) => {
          script.onload = resolve;
          script.onerror = () => reject(new Error("Could not load " + value));
          document.head.append(script);
        });
      }
      loaded.add(value);
    }
  }

  function clear() {
    for (const manager of views) {
      for (const view of manager.roots) view.remove();
    }
    views = [];
    root.replaceChildren();
  }

  function syncContainer() {
    const fixed = bridge.hostContext.containerDimensions?.height != null;
    document.documentElement.classList.toggle("pn-mcp-fixed-height", fixed);
    root.style.height = !fixed && current?.height ? current.height + "px" : "";
  }

  function render(payload) {
    rendering = rendering.then(() => renderNow(payload)).catch(err => {
      setState("error", "The view could not be rendered: " + (err.message || err));
    });
  }

  async function renderNow(payload) {
    await loadResources(payload.resources);
    clear();
    current = payload;
    link.hidden = true;
    clearTimeout(linkTimer);
    const theme = renderedTheme = resolveTheme(payload);
    const follow = payload.theme === "auto";
    syncContainer();
    const doc = structuredClone(payload.doc);
    document.documentElement.dataset.theme = theme;
    const style = hostStyle();
    const objects = models(doc);
    patchStylesheets(objects, theme, follow);
    patchMaterial(objects, theme, follow, style);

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
    if (!embed && objects.some(o => o.name === "panel.models.vega.VegaPlot")) {
      throw new Error("Vega did not load.");
    }
    if (embed) {
      window.vegaEmbed = (el, spec, options = {}) => {
        if (follow && !options.theme && typeof options.config !== "string") {
          const labels = {labelColor: style.text, titleColor: style.text};
          const config = {
            background: "transparent", axis: labels, legend: labels,
            header: labels, title: {color: style.text}, text: {color: style.text},
            ...options.config
          };
          options = {...options, config};
        }
        const plot = embed(el, spec, options);
        plots.push(plot);
        return plot;
      };
    }
    const {use_theme} = Bokeh.require("core/properties");
    use_theme(bokehTheme(theme, follow, style));
    try {
      views = await Bokeh.embed.embed_items({snapshot: doc}, [
        {docid: "snapshot", roots, root_ids: payload.roots}
      ]);
      await Promise.all(plots);
    } finally {
      if (embed) window.vegaEmbed = embed;
      use_theme(null);
    }
    if (payload.link) link.textContent = "Open in " + payload.link.label;
    setState("rendered");
    syncFullscreenButton();
    window.dispatchEvent(new Event("pn-mcp-rendered"));
  }

  link.onclick = async () => {
    const target = current.link;
    const label = "Open in " + target.label;
    clearTimeout(linkTimer);
    link.textContent = label;
    try {
      const response = await bridge.request("ui/open-link", {url: target.url});
      if (response.isError) throw new Error("Link refused");
    } catch {
      if (current?.link !== target) return;
      link.textContent = "Could not open " + target.label;
      linkTimer = setTimeout(() => { link.textContent = label; }, 2500);
    }
  };

  async function handleResult(result) {
    const meta = result._meta?.panel;
    if (result.isError) {
      const text = result.content?.find(block => block.type === "text")?.text;
      setState("error", text || "The tool call failed.");
      return;
    }
    setState("loading", "Loading…");
    let doc = meta?.document;
    if (meta?.handle) {
      const response = await bridge.request("tools/call", {
        name: meta.tool, arguments: {handle: meta.handle}
      });
      const fetched = response._meta?.panel;
      if (fetched?.expired) {
        setState("expired", "This view has expired, re-run the tool to see it again.");
        return;
      }
      doc = fetched?.document;
    }
    if (!doc) throw new Error("The tool result does not contain a Panel document.");
    render(await decode(doc));
  }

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
      handleResult(params).catch(err => setState("error", "The view could not be loaded: " + err.message));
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
      clear();
      current = null;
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
