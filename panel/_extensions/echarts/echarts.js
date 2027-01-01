import * as echarts from "echarts"
import "echarts/theme/v5.js"

let glReady
const cleanup = new WeakMap()

function loadGL(model) {
  if (!glReady) {
    const canvas = document.createElement("canvas")
    const context = canvas.getContext("webgl") || canvas.getContext("experimental-webgl")
    if (!context) return null
    // Browsers limit the number of live contexts per page.
    context.getExtension("WEBGL_lose_context")?.loseContext()
    const url = model.esm.files?.["echarts-gl.js"] ?? new URL("./echarts-gl.js", import.meta.url).href
    glReady = import(url).then(module => module.default(echarts)).catch(error => {
      glReady = null
      throw error
    })
  }
  return glReady
}

// pyecharts wraps JsCode expressions in markers. Never interpret ordinary
// strings (including ECharts format templates) as code.
function decode(value) {
  if (typeof value === "string") {
    const match = value.match(/^--x_x--0_0--([\s\S]*?)--x_x--0_0--$/)
    if (match) return new Function("echarts", `"use strict"; return (\n${match[1]}\n);`)(echarts)
  } else if (Array.isArray(value)) {
    return value.map(decode)
  } else if (value && Object.getPrototypeOf(value) === Object.prototype) {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, decode(item)]))
  }
  return value
}

function send(model, type, query, event) {
  const {event: pointer, ...data} = event ?? {}
  const mouse = pointer?.event
  // Let Panel serialize the native mouse fields and DOM targets. ECharts
  // events like datazoom have no underlying DOM event.
  if (mouse) data.event = {detail: mouse.detail}
  const detail = {type, query, data}
  model.send_event("echarts", new Proxy(mouse ?? {}, {
    get(target, key) { return key === "detail" ? detail : target[key] },
  }))
}

function subscribe(chart, model) {
  const subscriptions = []
  function on(type, query, callback) {
    if (query == null) chart.on(type, callback)
    else chart.on(type, query, callback)
    subscriptions.push([type, callback])
  }
  for (const [type, queries] of Object.entries(model._event_config)) {
    for (const query of queries) on(type, query, event => send(model, type, query, event))
  }
  for (const [type, handlers] of Object.entries(model._js_events)) {
    for (const {query, callback} of handlers) on(type, query, event => callback.execute(chart, event))
  }
  return () => {
    for (const [type, callback] of subscriptions) chart.off(type, callback)
  }
}

function chartTheme(model, el) {
  if (model.theme === "v6") return null
  if (model.theme === "light") return "v5"
  if (model.theme === "dark") return "dark"
  const style = getComputedStyle(el)
  const scheme = style.getPropertyValue("--code-color-scheme").trim()
  if (scheme) return scheme === "dark" ? "dark" : "v5"
  // Material UI 0.17 predates --code-color-scheme but switches icon filters.
  const filter = style.getPropertyValue("--panel-icon-filter").trim()
  if (filter) return filter === "invert(1)" ? "dark" : "v5"
  // Panel templates load the theme at :root, outside the :host color scheme.
  const rgb = style.getPropertyValue("--panel-background-rgb").trim()
  if (rgb) {
    const [r, g, b] = rgb.split(",").map(Number)
    return 0.299 * r + 0.587 * g + 0.114 * b < 128 ? "dark" : "v5"
  }
  return model._dark ? "dark" : "v5"
}

// ECharts merges nested objects, so an omitted key would retain its old value.
function droppedOption(before, after) {
  if (!before || typeof before !== "object" || Array.isArray(before)) return false
  if (!after || typeof after !== "object") return true
  return Object.keys(before).some(key => !Object.hasOwn(after, key) || droppedOption(before[key], after[key]))
}

export function render({model, el, view}) {
  cleanup.get(view)?.()
  const gauge = model.class_name === "Gauge"
  let chart, theme, renderer, unsubscribe, previousGauge
  let revision = 0
  let dirty = true
  let gl = false
  let removed = false

  function dispose() {
    if (!chart) return
    unsubscribe?.()
    const contexts = []
    chart.getZr()?.painter?.eachOtherLayer?.(layer => {
      if (layer.renderer?.gl) contexts.push(layer.renderer.gl)
    })
    chart.dispose()
    for (const context of contexts) context.getExtension("WEBGL_lose_context")?.loseContext()
    chart = unsubscribe = null
  }

  function listen() {
    if (gauge || !chart) return
    unsubscribe?.()
    unsubscribe = subscribe(chart, model)
  }

  function resizeChart() {
    if (el.clientWidth !== chart.getWidth() || el.clientHeight !== chart.getHeight()) chart.resize()
  }

  async function plot() {
    dirty = true
    const current = ++revision
    // Panel updates object and its GL resource in the same patch.
    await Promise.resolve()
    if (current !== revision || removed) return
    if (model._gl) {
      const ready = loadGL(model)
      if (!ready) {
        dispose()
        el.textContent = "This browser can't draw this chart: WebGL is unavailable"
        return
      }
      await ready
    }
    if (removed || current !== revision || !el.clientWidth || !el.clientHeight) return
    const next = chartTheme(model, el)
    if (!chart || renderer !== model.renderer || theme !== next || gl !== !!model._gl) {
      // GL installs disposal hooks at init. Carry the 2D chart over when adding GL.
      const base = !gl && model._gl && !model.options?.notMerge && chart?.getOption()
      gl = !!model._gl
      dispose()
      theme = next
      renderer = model.renderer
      el.replaceChildren()
      chart = echarts.init(el, theme, {renderer})
      if (base) chart.setOption(base, {silent: true, lazyUpdate: true})
      listen()
    } else resizeChart()
    for (const [name, geoJSON] of Object.entries(model.maps ?? {})) {
      if (echarts.getMap(name)?.geoJSON !== geoJSON) echarts.registerMap(name, geoJSON)
    }
    const option = gauge ? model._spec : model.object
    dirty = false
    if (option == null || !Object.keys(option).length) chart.clear()
    else if (gauge) {
      const series = option.series[0]
      chart.setOption(decode(option), {notMerge: droppedOption(previousGauge, series)})
      previousGauge = series
    } else chart.setOption(decode(option), model.options)
  }

  function resize() {
    if (!el.clientWidth || !el.clientHeight) return
    if (dirty || !chart || theme !== chartTheme(model, el)) plot()
    else resizeChart()
  }

  const size = new ResizeObserver(resize)
  size.observe(el)
  const styles = new MutationObserver(() => {
    if (chart && theme !== chartTheme(model, el)) plot()
  })
  styles.observe(document.head, {childList: true, subtree: true})
  for (let root = el.getRootNode(); root.host; root = root.host.getRootNode()) {
    for (const style of root.querySelectorAll("#styles-panel-mui, #global-styles-panel-mui")) {
      styles.observe(style, {childList: true})
    }
  }
  const options = gauge ? ["_spec"] : ["object", "_gl", "theme", "renderer", "maps"]
  const events = ["_event_config", "_js_events"]
  model.on(options, plot)
  if (!gauge) model.on(events, listen)
  function remove() {
    removed = true
    model.off(options, plot)
    if (!gauge) model.off(events, listen)
    model.off("remove", remove)
    size.disconnect()
    styles.disconnect()
    dispose()
    cleanup.delete(view)
  }
  cleanup.set(view, remove)
  model.on("remove", remove)
}
