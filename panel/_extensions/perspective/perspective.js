import perspective from "@perspective-dev/client"
import perspective_viewer from "@perspective-dev/viewer"
import "@perspective-dev/viewer-datagrid"
import "@perspective-dev/viewer-charts"
import "@perspective-dev/viewer/themes"
import viewerWasm from "@perspective-dev/viewer/dist/wasm/perspective-viewer.wasm"
import serverWasm from "@perspective-dev/server/dist/wasm/perspective-server.wasm"
import migrateWasm from "@perspective-dev/client/dist/wasm/perspective-migrate.wasm"

const THEMES = {
  pro: "Pro Light",
  "pro-dark": "Pro Dark",
  blueprint: "Blueprint",
  botanical: "Botanical",
  dracula: "Dracula",
  eggplant: "Eggplant",
  gruvbox: "Gruvbox Light",
  "gruvbox-dark": "Gruvbox Dark",
  ledger: "Ledger",
  monokai: "Monokai",
  nord: "Nord",
  phosphor: "Phosphor",
  solarized: "Solarized",
  "solarized-dark": "Solarized Dark",
  vaporwave: "Vaporwave",
  velvet: "Velvet",
}

const PLUGINS = {
  datagrid: "Datagrid",
  d3_x_bar: "X Bar",
  d3_y_bar: "Y Bar",
  d3_xy_line: "X/Y Line",
  d3_y_line: "Y Line",
  d3_y_area: "Y Area",
  d3_y_scatter: "Y Scatter",
  d3_xy_scatter: "X/Y Scatter",
  d3_treemap: "Treemap",
  d3_candlestick: "Candlestick",
  d3_sunburst: "Sunburst",
  d3_heatmap: "Heatmap",
  d3_ohlc: "OHLC",
  box: "Box",
  density: "Density",
  map_scatter: "Map Scatter",
  map_line: "Map Line",
  map_density: "Map Density",
}

function objectFlip(obj) {
  const ret = {}
  for (const key of Object.keys(obj)) {
    ret[obj[key]] = key
  }
  return ret
}

const PLUGINS_REVERSE = objectFlip(PLUGINS)
const THEMES_REVERSE = objectFlip(THEMES)

function pluginName(plugin) {
  return plugin === "hypergrid" ? PLUGINS.datagrid : PLUGINS[plugin]
}

const SELECT_MODES = ["SELECT_ROW", "SELECT_COLUMN", "SELECT_REGION", "SELECT_ROW_TREE"]

function editMode(editable, selectable, current) {
  if (editable === true) {
    return "EDIT"
  } else if (selectable === true) {
    return current != null && SELECT_MODES.includes(current) ? current : "SELECT_ROW"
  }
  return "READ_ONLY"
}

// Options of the datagrid's column and plugin config that Perspective
// renamed or restructured since 2.x.
const LEGACY_DATE_KEYS = ["dateStyle", "timeStyle", "timeZone"]
const LEGACY_COLUMN_KEYS = [
  "number_fg_mode", "number_bg_mode", "pos_fg_color", "neg_fg_color", "pos_bg_color",
  "neg_bg_color", "string_color_mode", "datetime_color_mode", "format", "color", "fixed",
  ...LEGACY_DATE_KEYS,
]
const LEGACY_PLUGIN_KEYS = ["columns", "editable", "selectable"]

function isLegacy(plugin_config, columns_config) {
  return (
    LEGACY_PLUGIN_KEYS.some((key) => key in plugin_config) ||
    Object.values(columns_config).some((config) => (
      config != null && LEGACY_COLUMN_KEYS.some((key) => key in config)
    ))
  )
}

// The upstream migration leaves the top-level date and precision options
// alone, which the current schema nests under date_format and number_format.
function nestFormats(columns_config) {
  const nested = {}
  for (const [col, config] of Object.entries(columns_config)) {
    if (config == null) {
      nested[col] = config
      continue
    }
    const {fixed, ...rest} = config
    const date_format = {...rest.date_format}
    for (const key of LEGACY_DATE_KEYS) {
      if (key in rest) {
        date_format[key] = rest[key]
        delete rest[key]
      }
    }
    if (Object.keys(date_format).length > 0) {
      rest.date_format = date_format
    }
    if (fixed != null) {
      rest.number_format = {...rest.number_format, minimumFractionDigits: fixed, maximumFractionDigits: fixed}
    }
    nested[col] = rest
  }
  return nested
}

let initialized = null
let themeCSS = null

async function loadThemes(url) {
  let css
  try {
    const response = await fetch(url)
    if (!response.ok) throw Error(`Perspective themes: ${response.status}`)
    css = await response.text()
  } catch (error) {
    // Use built-in styles for this viewer, but let later viewers retry.
    themeCSS = null
    console.warn(error)
    return ""
  }
  // Browsers ignore @property declarations in shadow roots.
  if (!document.querySelector("style[data-panel-perspective-properties]")) {
    const style = document.createElement("style")
    style.dataset.panelPerspectiveProperties = ""
    style.textContent = css.match(/@property[^{]*\{[^}]*\}/g)?.join("") ?? ""
    document.head.append(style)
  }
  return css
}

function initializeAssets(model) {
  const asset = (path) => model.esm.files?.[path.split("/").pop()] ?? new URL(path, import.meta.url)
  const load = (path) => () => fetch(asset(path))
  initialized ??= perspective.init({
    viewer: load(viewerWasm), server: load(serverWasm), migrate: load(migrateWasm),
  }).catch((error) => {
    initialized = null
    throw error
  })
  themeCSS ??= loadThemes(asset("perspective.bundle.css"))
  return Promise.all([initialized, themeCSS])
}

// Every viewer on the page shares one engine and hosts its own table on it,
// so a page with many panes does not start a worker and wasm instance apiece.
let WORKER = null
const teardowns = new WeakMap()

async function sharedWorker() {
  WORKER ??= {promise: perspective.worker(), users: 0}
  const entry = WORKER
  // Reserve the worker before yielding to a previous viewer's teardown.
  entry.users++
  let client
  try {
    client = await entry.promise
  } catch (error) {
    entry.users--
    if (WORKER === entry) WORKER = null
    throw error
  }
  return {
    client,
    release() {
      if (--entry.users === 0) {
        if (WORKER === entry) WORKER = null
        client.terminate()
      }
    },
  }
}

const STYLES = "__styles__"

export function render({view, model, data, el}) {
  // Panel clears remove callbacks on rerender and may replace the container.
  const owner = view ?? el
  teardowns.get(owner)?.()
  const listeners = new AbortController()
  const {signal} = listeners
  const container = document.createElement("div")
  container.className = "pnx-perspective-viewer"
  container.style.width = "100%"
  container.style.height = "100%"
  container.style.zIndex = "0"
  el.append(container)

  const viewer = document.createElement("perspective-viewer")
  viewer.style.height = "100%"
  viewer.style.width = "100%"
  container.append(viewer)

  let table = null
  let candidate = null
  let worker = null
  let updating = false
  let currentConfig = null
  let currentPlugin = null
  let loaded = false
  // Changes that arrive while the viewer loads are applied once it has.
  let missed = {data: false, schema: false, config: {}}
  const pluginConfigs = new Map()
  let pending = null
  let restoring = Promise.resolve()

  function enqueue(fn) {
    restoring = restoring.then(() => signal.aborted ? undefined : fn()).catch((error) => {
      if (!signal.aborted) console.warn(error)
    })
    return restoring
  }

  function getColumns() {
    const columns = model.columns
    return columns == null || columns.length === 0 ? Object.keys(model.schema || {}) : columns
  }

  function getData() {
    const out = {}
    const source = model.source
    if (!source) {
      return out
    }
    const columns = source.columns()
    if (columns.length === 0) {
      return out
    }
    // BokehJS does not truncate a plain Array column when a stream into it
    // with a rollover arrives as a typed array, leaving stale rows at its end.
    const length = Math.min(...columns.map((col) => source.get_array(col).length))
    for (const column of columns) {
      let array = source.get_array(column)
      if (array.length > length) {
        array = array.slice(0, length)
      }
      if (model.schema?.[column] === "datetime" && array.includes(-9223372036854776)) {
        array = array.map((v) => v === -9223372036854776 ? null : v)
      }
      out[column] = array
    }
    return out
  }

  // The plugin and column config, upgraded to the current schema when they
  // were written for an earlier Perspective release.
  async function styles() {
    let plugin_config = {...(model.plugin_config || {})}
    let columns_config = {...(model.columns_config || {})}
    const plugin = pluginName(model.plugin)
    const migrated = isLegacy(plugin_config, columns_config)
    if (migrated) {
      const {value, notices} = await perspective_viewer.migrate(
        "viewer", {plugin, plugin_config, columns_config: nestFormats(columns_config)}, "2.0.0",
      )
      if (notices.length) {
        console.warn("Perspective could not upgrade some of the plugin_config and columns_config options:", notices)
      }
      plugin_config = value.plugin_config ?? {}
      columns_config = value.columns_config ?? {}
    }
    if (plugin === PLUGINS.datagrid) {
      plugin_config = {
        ...plugin_config,
        edit_mode: editMode(model.editable, model.selectable, plugin_config.edit_mode),
      }
    }
    return {plugin_config, columns_config, migrated}
  }

  // Reflects an upgraded plugin and column config back onto the model.
  async function syncStyles() {
    const {plugin_config, columns_config} = await viewer.save()
    if (signal.aborted) return
    updating = true
    try {
      data.setv({plugin_config, columns_config})
    } finally {
      updating = false
    }
  }

  function viewerConfig() {
    const config = {
      plugin: pluginName(model.plugin),
      settings: model.settings,
      theme: THEMES[model.theme],
      title: model.title,
      group_by: model.group_by ?? [],
      split_by: model.split_by ?? [],
      aggregates: model.aggregates ?? {},
      expressions: model.expressions ?? {},
      filter: model.filters ?? [],
      sort: model.sort ?? [],
    }
    if (model.columns != null && model.columns.length > 0) {
      config.columns = model.columns
    }
    return config
  }

  // The new data may lack columns the current config refers to, which the
  // viewer would reject, so those references are dropped.
  function validConfig() {
    const config = viewerConfig()
    const schemaKeys = Object.keys(model.schema || {})
    const available = new Set([...schemaKeys, ...Object.keys(config.expressions)])
    const valid = (col) => col == null || available.has(col)
    const columns = config.columns ?? []
    config.columns = columns.length && columns.every(valid) ? columns : schemaKeys
    config.group_by = config.group_by.filter(valid)
    config.split_by = config.split_by.filter(valid)
    config.sort = config.sort.filter(([col]) => valid(col))
    config.filter = config.filter.filter(([col]) => valid(col))
    config.aggregates = Object.fromEntries(Object.entries(config.aggregates).filter(([col]) => valid(col)))
    return config
  }

  // Properties changed together, e.g. columns along with the expressions
  // they reference, have to reach the viewer in a single restore.
  function queueRestore(update) {
    if (pending == null) {
      pending = {}
      queueMicrotask(() => {
        const next = pending
        pending = null
        void enqueue(async () => {
          let migrated = false
          if (STYLES in next) {
            delete next[STYLES]
            const resolved = await styles()
            if (signal.aborted) return
            migrated = resolved.migrated
            // The viewer merges columns_config by column, an empty config
            // clears the columns that were dropped.
            const {columns_config} = await viewer.save()
            if (signal.aborted) return
            for (const col of Object.keys(columns_config ?? {})) {
              if (!(col in resolved.columns_config)) {
                resolved.columns_config[col] = {}
              }
            }
            next.plugin_config = resolved.plugin_config
            next.columns_config = resolved.columns_config
          }
          await viewer.restore(next)
          if (migrated && !signal.aborted) {
            await syncStyles()
          }
        })
      })
    }
    Object.assign(pending, update)
  }

  function setData() {
    if (!loaded) {
      missed.data = true
      return
    }
    const source = model.source
    if (!source) {
      return
    }
    const cols = source.columns()
    const schema = model.schema || {}
    if (cols.length !== Object.keys(schema).length || cols.some((col) => !(col in schema))) {
      return
    }
    const current = getData()
    void enqueue(() => {
      // A schema change in the same patch reloads the table with these rows.
      if (schema === model.schema) return table?.replace(current)
    })
  }

  async function reload() {
    const old = table
    const next = await worker.client.table(model.schema)
    if (signal.aborted) {
      await next.delete().catch(() => {})
      return
    }
    // During restore either table may be attached. Teardown owns both until
    // the viewer has detached, otherwise the worker refuses to delete them.
    candidate = next
    try {
      await next.update(getData())
      if (signal.aborted) return
      if (!old) {
        const theme = THEMES[model.theme]
        const themes = [theme, ...Object.values(THEMES).filter((t) => t !== theme)]
        await viewer.resetThemes(themes).catch(() => {})
        if (signal.aborted) return
        await viewer.load(worker.client)
        if (signal.aborted) return
      }
      const [{migrated, ...resolvedStyles}, name, previous] = await Promise.all([
        styles(), next.get_name(), old ? viewer.save() : null,
      ])
      if (signal.aborted) return
      const config = old ? validConfig() : viewerConfig()
      try {
        await viewer.restore({table: name, ...config, ...resolvedStyles})
      } catch (error) {
        if (signal.aborted) return
        if (previous) await recover(previous)
        if (!old) {
          console.warn(error)
          teardown()
          return
        }
        if (!signal.aborted) throw error
      }
      if (signal.aborted) return
      table = next
      candidate = null
      await old?.delete().catch(() => {})
      if (!old && migrated && !signal.aborted) await syncStyles()
    } finally {
      if (candidate === next) {
        candidate = null
        await next.delete().catch(() => {})
      }
    }
  }

  async function recover(previous) {
    try {
      const current = await viewer.save()
      if (!signal.aborted && current.table !== previous.table) await viewer.restore(previous)
    } catch (error) {
      if (signal.aborted) return
      console.warn(error)
      teardown()
    }
  }

  function syncConfig() {
    if (updating || signal.aborted) return
    viewer.save().then((config) => {
      if (signal.aborted) {
        return
      }
      if (config.plugin !== currentPlugin) {
        pluginConfigs.set(currentPlugin, {
          columns: currentConfig.columns,
          columns_config: currentConfig.columns_config,
          plugin_config: currentConfig.plugin_config,
        })
        if (pluginConfigs.has(config.plugin)) {
          const overrides = pluginConfigs.get(config.plugin)
          viewer.restore(overrides).catch(() => {})
          config = {...config, ...overrides}
        }
      }
      currentConfig = config
      currentPlugin = config.plugin
      const props = {}
      for (const key of Object.keys(config)) {
        const option = key === "filter" ? "filters" : key
        let value = config[key]
        if (value === undefined || option === "schema" || option === "source" || !(option in data.properties)) {
          continue
        }
        if (option === "plugin") {
          if (!(value in PLUGINS_REVERSE)) {
            continue
          }
          value = PLUGINS_REVERSE[value]
        } else if (option === "theme") {
          if (!(value in THEMES_REVERSE)) {
            continue
          }
          value = THEMES_REVERSE[value]
        } else if (option === "plugin_config" && config.plugin === PLUGINS.datagrid) {
          const mode = value?.edit_mode ?? "READ_ONLY"
          props.editable = mode === "EDIT"
          if (mode !== "EDIT") {
            props.selectable = SELECT_MODES.includes(mode)
          }
        }
        props[option] = value
      }
      updating = true
      try {
        data.setv(props)
      } finally {
        updating = false
      }
    }).catch((error) => { if (!signal.aborted) console.warn(error) })
  }

  const restore = (update) => () => {
    if (updating) {
      return
    } else if (loaded) {
      queueRestore(update())
    } else {
      Object.assign(missed.config, update())
    }
  }

  model.on("schema", () => {
    if (loaded) {
      void enqueue(() => reload())
    } else {
      missed.schema = true
    }
  })
  model.on("columns", restore(() => ({columns: getColumns()})))
  model.on("expressions", restore(() => ({expressions: model.expressions ?? {}})))
  model.on("split_by", restore(() => ({split_by: model.split_by ?? []})))
  model.on("group_by", restore(() => ({group_by: model.group_by ?? []})))
  model.on("aggregates", restore(() => ({aggregates: model.aggregates ?? {}})))
  model.on("filters", restore(() => ({filter: model.filters ?? []})))
  model.on("sort", restore(() => ({sort: model.sort ?? []})))
  model.on("settings", restore(() => ({settings: model.settings})))
  model.on("title", restore(() => ({title: model.title})))
  model.on("theme", restore(() => ({theme: THEMES[model.theme]})))
  model.on("plugin", restore(() => ({plugin: pluginName(model.plugin)})))
  model.on(["plugin_config", "columns_config", "selectable", "editable"], restore(() => ({[STYLES]: true})))

  const source = model.source
  source.properties.data.change.connect(setData)
  source.streaming.connect(setData)
  source.patching.connect(setData)

  async function teardown() {
    if (signal.aborted) return
    listeners.abort()
    teardowns.delete(owner)
    source.properties.data.change.disconnect(setData)
    source.streaming.disconnect(setData)
    source.patching.disconnect(setData)
    const tables = [table, candidate]
    table = candidate = null
    await viewer.delete?.().catch(() => {})
    await Promise.allSettled(tables.map((item) => item?.delete()))
    worker?.release()
  }

  teardowns.set(owner, teardown)
  model.on("remove", teardown)

  async function initialize() {
    const [, css] = await initializeAssets(model)
    if (signal.aborted) return
    const style = document.createElement("style")
    style.textContent = css
    container.prepend(style)
    await customElements.whenDefined("perspective-viewer")
    if (signal.aborted) return
    const acquired = await sharedWorker()
    if (signal.aborted) {
      acquired.release()
      return
    }
    worker = acquired
    await reload()
    if (signal.aborted) return
    currentConfig = await viewer.save()
    if (signal.aborted) return
    currentPlugin = currentConfig.plugin
    viewer.addEventListener("perspective-config-update", syncConfig, {signal})
    viewer.addEventListener("perspective-click", (event) => {
      const {config, column_names, row} = event.detail
      model.send_msg({type: "click", config, column_names, row})
    }, {signal})
    loaded = true
    const caught = missed
    missed = {data: false, schema: false, config: {}}
    if (caught.schema) {
      void enqueue(() => reload())
    } else if (caught.data) {
      setData()
    }
    if (Object.keys(caught.config).length) {
      queueRestore(caught.config)
    }
  }

  initialize().catch((e) => {
    if (!signal.aborted) {
      console.error(e)
      teardown()
    }
  })
}
