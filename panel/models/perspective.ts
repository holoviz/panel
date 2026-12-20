import {ModelEvent} from "@bokehjs/core/bokeh_events"
import {div} from "@bokehjs/core/dom"
import type * as p from "@bokehjs/core/properties"
import {ColumnDataSource} from "@bokehjs/models/sources/column_data_source"
import {HTMLBox, HTMLBoxView, set_size} from "./layout"
import type {Attrs} from "@bokehjs/core/types"

const THEMES: {[key: string]: string} = {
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

const PLUGINS: {[key: string]: string} = {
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

function objectFlip(obj: {[key: string]: string}): {[key: string]: string} {
  const ret: {[key: string]: string} = {}
  for (const key of Object.keys(obj)) {
    ret[obj[key]] = key
  }
  return ret
}

const PLUGINS_REVERSE = objectFlip(PLUGINS)
const THEMES_REVERSE = objectFlip(THEMES)

function plugin_name(plugin: string): string {
  return plugin === "hypergrid" ? PLUGINS.datagrid : PLUGINS[plugin]
}

const SELECT_MODES = ["SELECT_ROW", "SELECT_COLUMN", "SELECT_REGION", "SELECT_ROW_TREE"]

function edit_mode(editable: boolean | null, selectable: boolean | null, current?: string): string {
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

function is_legacy(plugin_config: any, columns_config: any): boolean {
  return (
    LEGACY_PLUGIN_KEYS.some((key) => key in plugin_config) ||
    Object.values(columns_config).some((config: any) => (
      config != null && LEGACY_COLUMN_KEYS.some((key) => key in config)
    ))
  )
}

// The upstream migration leaves the top-level date and precision options
// alone, which the current schema nests under date_format and number_format.
function nest_formats(columns_config: any): any {
  const nested: any = {}
  for (const [col, config] of Object.entries<any>(columns_config)) {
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

// Every viewer on the page shares one engine and hosts its own table on it,
// so a page with many panes does not start a worker and wasm instance apiece.
let WORKER: Promise<any> | null = null

function shared_worker(): Promise<any> {
  if (WORKER == null) {
    const worker: Promise<any> = (window as any).perspective.worker()
    worker.catch(() => { WORKER = null })
    WORKER = worker
  }
  return WORKER
}

const STYLES = "__styles__"

export class PerspectiveClickEvent extends ModelEvent {
  constructor(readonly config: any, readonly column_names: string[], readonly row: any[]) {
    super()
  }

  protected override get event_values(): Attrs {
    return {model: this.origin, config: this.config, column_names: this.column_names, row: this.row}
  }

  static {
    this.prototype.event_name = "perspective-click"
  }
}

export class PerspectiveView extends HTMLBoxView {
  declare model: Perspective

  perspective_element: any
  table: any
  _candidate: any = null
  worker: any
  _updating: boolean = false
  _listeners = new AbortController()
  _current_config: any = null
  _current_plugin: string | null = null
  _loaded: boolean = false
  // Changes that arrive while the viewer loads are applied once it has.
  _missed: {data: boolean, schema: boolean, config: any} = {data: false, schema: false, config: {}}
  _plugin_configs: any = new Map()
  _pending: any = null
  _restoring: Promise<void> = Promise.resolve()

  override connect_signals(): void {
    super.connect_signals()

    this.connect(this.model.source.properties.data.change, () => this.setData())
    this.connect(this.model.source.streaming, () => this.stream())
    this.connect(this.model.source.patching, () => this.patch())

    const {
      schema, columns, columns_config, expressions, split_by, group_by,
      aggregates, filters, sort, plugin, plugin_config, selectable, editable,
      theme, title, settings,
    } = this.model.properties

    const restore = (update: () => any) => {
      return () => {
        if (this._updating) {
          return
        } else if (this._loaded) {
          this.queue_restore(update())
        } else {
          Object.assign(this._missed.config, update())
        }
      }
    }

    this.on_change(schema, () => {
      if (this._loaded) {
        void this.enqueue(() => this.reload())
      } else {
        this._missed.schema = true
      }
    })
    this.on_change(columns, restore(() => ({columns: this.columns})))
    this.on_change(expressions, restore(() => ({expressions: this.model.expressions ?? {}})))
    this.on_change(split_by, restore(() => ({split_by: this.model.split_by ?? []})))
    this.on_change(group_by, restore(() => ({group_by: this.model.group_by ?? []})))
    this.on_change(aggregates, restore(() => ({aggregates: this.model.aggregates ?? {}})))
    this.on_change(filters, restore(() => ({filter: this.model.filters ?? []})))
    this.on_change(sort, restore(() => ({sort: this.model.sort ?? []})))
    this.on_change(settings, restore(() => ({settings: this.model.settings})))
    this.on_change(title, restore(() => ({title: this.model.title})))
    this.on_change(theme, restore(() => ({theme: THEMES[this.model.theme]})))
    this.on_change(plugin, restore(() => ({plugin: plugin_name(this.model.plugin)})))
    this.on_change([plugin_config, columns_config, selectable, editable], restore(() => ({[STYLES]: true})))
  }

  // Properties changed together, e.g. columns along with the expressions
  // they reference, have to reach the viewer in a single restore.
  queue_restore(update: any): void {
    if (this._pending == null) {
      const viewer = this.perspective_element
      const pending: any = this._pending = {}
      queueMicrotask(() => {
        if (viewer !== this.perspective_element) {
          return
        }
        this._pending = null
        void this.enqueue(async () => {
          let migrated = false
          if (STYLES in pending) {
            delete pending[STYLES]
            const styles = await this.styles()
            if (viewer !== this.perspective_element) {
              return
            }
            migrated = styles.migrated
            // The viewer merges columns_config by column, an empty config
            // clears the columns that were dropped.
            const {columns_config} = await viewer.save()
            if (viewer !== this.perspective_element) {
              return
            }
            for (const col of Object.keys(columns_config ?? {})) {
              if (!(col in styles.columns_config)) {
                styles.columns_config[col] = {}
              }
            }
            pending.plugin_config = styles.plugin_config
            pending.columns_config = styles.columns_config
          }
          await viewer.restore(pending)
          if (migrated && viewer === this.perspective_element) {
            await this.sync_styles()
          }
        })
      })
    }
    Object.assign(this._pending, update)
  }

  enqueue(fn: () => Promise<void> | undefined): Promise<void> {
    const viewer = this.perspective_element
    this._restoring = this._restoring.then(() => {
      return viewer === this.perspective_element ? fn() : undefined
    }).catch((e: any) => console.warn(e))
    return this._restoring
  }

  override remove(): void {
    this.teardown()
    super.remove()
  }

  // Leaking a viewer without calling delete() leaks its wasm memory.
  teardown(): void {
    const viewer = this.perspective_element
    const table = this.table
    const candidate = this._candidate
    this._candidate = null
    this._listeners.abort()
    this._listeners = new AbortController()
    this._pending = null
    this._restoring = Promise.resolve()
    this._loaded = false
    this._missed = {data: false, schema: false, config: {}}
    this.perspective_element = null
    this.table = null
    if (viewer != null) {
      viewer.delete().catch(() => {}).then(() => Promise.allSettled([table?.delete(), candidate?.delete()]))
    }
  }

  get columns(): (string | null)[] {
    const columns = this.model.columns
    return columns == null || columns.length === 0 ? Object.keys(this.model.schema) : columns
  }

  // The plugin and column config, upgraded to the current schema when they
  // were written for an earlier Perspective release.
  async styles(): Promise<{plugin_config: any, columns_config: any, migrated: boolean}> {
    let plugin_config = {...this.model.plugin_config}
    let columns_config = {...this.model.columns_config}
    const plugin = plugin_name(this.model.plugin)
    const migrated = is_legacy(plugin_config, columns_config)
    if (migrated) {
      const {value, notices} = await (window as any).perspective_viewer.migrate(
        "viewer", {plugin, plugin_config, columns_config: nest_formats(columns_config)}, "2.0.0",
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
        edit_mode: edit_mode(this.model.editable, this.model.selectable, plugin_config.edit_mode),
      }
    }
    return {plugin_config, columns_config, migrated}
  }

  // Reflects an upgraded plugin and column config back onto the model.
  async sync_styles(): Promise<void> {
    const viewer = this.perspective_element
    const {plugin_config, columns_config} = await viewer.save()
    if (viewer !== this.perspective_element) {
      return
    }
    this._updating = true
    try {
      this.model.setv({plugin_config, columns_config})
    } finally {
      this._updating = false
    }
  }

  get viewer_config(): any {
    const config: any = {
      plugin: plugin_name(this.model.plugin),
      settings: this.model.settings,
      theme: THEMES[this.model.theme],
      title: this.model.title,
      group_by: this.model.group_by ?? [],
      split_by: this.model.split_by ?? [],
      aggregates: this.model.aggregates ?? {},
      expressions: this.model.expressions ?? {},
      filter: this.model.filters ?? [],
      sort: this.model.sort ?? [],
    }
    if (this.model.columns != null && this.model.columns.length > 0) {
      config.columns = this.model.columns
    }
    return config
  }

  override render(): void {
    this.teardown()
    super.render()
    const container = div({
      class: "pnx-perspective-viewer",
      style: {
        zIndex: "0",
      },
    })
    set_size(container, this.model)
    this.shadow_el.appendChild(container)

    const viewer = document.createElement("perspective-viewer")
    viewer.style.height = "100%"
    viewer.style.width = "100%"
    container.appendChild(viewer)
    this.perspective_element = viewer
    this._initialize(viewer).catch((e: any) => {
      if (viewer === this.perspective_element) {
        console.error(e)
        this.teardown()
      }
    })
  }

  async _initialize(viewer: any): Promise<void> {
    // The resource registry has already resolved perspective by the time the
    // view renders, so there is nothing left to wait for here.
    const worker = await shared_worker()
    if (viewer !== this.perspective_element) {
      return
    }
    this.worker = worker
    await this.reload()
    if (viewer !== this.perspective_element) {
      return
    }
    const config = await viewer.save()
    if (viewer !== this.perspective_element) {
      return
    }
    this._current_config = config
    this._current_plugin = config.plugin
    const {signal} = this._listeners
    viewer.addEventListener("perspective-config-update", () => this.sync_config(), {signal})
    viewer.addEventListener("perspective-click", (event: any) => {
      const {config, column_names, row} = event.detail
      this.model.trigger_event(new PerspectiveClickEvent(config, column_names, row))
    }, {signal})
    this._loaded = true
    const missed = this._missed
    this._missed = {data: false, schema: false, config: {}}
    if (missed.schema) {
      void this.enqueue(() => this.reload())
    } else if (missed.data) {
      this.setData()
    }
    if (Object.keys(missed.config).length) {
      this.queue_restore(missed.config)
    }
  }

  async reload(): Promise<void> {
    const viewer = this.perspective_element
    if (viewer == null) {
      return
    }
    const old_table = this.table
    const table = await this.worker.table(this.model.schema)
    if (viewer !== this.perspective_element) {
      await table.delete()
      return
    }
    // Teardown must detach the viewer before deleting either table during restore.
    this._candidate = table
    try {
      await table.update(this.data)
      if (viewer !== this.perspective_element) {
        return
      }
      if (old_table == null) {
        const theme = THEMES[this.model.theme]
        const themes = [theme, ...Object.values(THEMES).filter(t => t !== theme)]
        await viewer.resetThemes(themes).catch(() => {})
        if (viewer !== this.perspective_element) {
          return
        }
        await viewer.load(this.worker)
        if (viewer !== this.perspective_element) {
          return
        }
      }
      const [{migrated, ...styles}, name, previous] = await Promise.all([
        this.styles(), table.get_name(), old_table == null ? null : viewer.save(),
      ])
      if (viewer !== this.perspective_element) {
        return
      }
      const config = old_table == null ? this.viewer_config : this.valid_config()
      try {
        await viewer.restore({table: name, ...config, ...styles})
      } catch (e) {
        if (viewer === this.perspective_element) {
          if (previous != null) {
            await this.recover(viewer, previous)
          } else {
            console.warn(e)
            this.teardown()
          }
          throw e
        }
        return
      }
      if (viewer !== this.perspective_element) {
        return
      }
      this.table = table
      this._candidate = null
      await old_table?.delete().catch(() => {})
      if (migrated && old_table == null && viewer === this.perspective_element) {
        await this.sync_styles()
      }
    } finally {
      if (this._candidate === table) {
        this._candidate = null
        await table.delete().catch(() => {})
      }
    }
  }

  // A failed restore can already have attached the new table.
  async recover(viewer: any, previous: any): Promise<void> {
    try {
      const {table} = await viewer.save()
      if (viewer === this.perspective_element && table !== previous.table) {
        await viewer.restore(previous)
      }
    } catch (e) {
      if (viewer === this.perspective_element) {
        console.warn(e)
        this.teardown()
      }
    }
  }

  // The new data may lack columns the current config refers to, which the
  // viewer would reject, so those references are dropped.
  valid_config(): any {
    const config = this.viewer_config
    const available = new Set([...Object.keys(this.model.schema), ...Object.keys(config.expressions)])
    const valid = (col: any) => col == null || available.has(col)
    const columns = config.columns ?? []
    config.columns = columns.length && columns.every(valid) ? columns : Object.keys(this.model.schema)
    config.group_by = config.group_by.filter(valid)
    config.split_by = config.split_by.filter(valid)
    config.sort = config.sort.filter(([col]: any[]) => valid(col))
    config.filter = config.filter.filter(([col]: any[]) => valid(col))
    config.aggregates = Object.fromEntries(Object.entries(config.aggregates).filter(([col]) => valid(col)))
    return config
  }

  sync_config(): boolean {
    if (this._updating) {
      return true
    }
    const viewer = this.perspective_element
    viewer.save().then((config: any) => {
      if (viewer !== this.perspective_element) {
        return
      }
      if (config.plugin !== this._current_plugin) {
        this._plugin_configs.set(this._current_plugin, {
          columns: this._current_config.columns,
          columns_config: this._current_config.columns_config,
          plugin_config: this._current_config.plugin_config,
        })
        if (this._plugin_configs.has(config.plugin)) {
          const overrides = this._plugin_configs.get(config.plugin)
          viewer.restore(overrides).catch(() => {})
          config = {...config, ...overrides}
        }
      }
      this._current_config = config
      this._current_plugin = config.plugin
      const props: any = {}
      for (const key of Object.keys(config)) {
        const option = key === "filter" ? "filters" : key
        let value = config[key]
        if (value === undefined || option === "schema" || option === "source" || !(option in this.model.properties)) {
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
      this._updating = true
      try {
        this.model.setv(props)
      } finally {
        this._updating = false
      }
    }).catch(() => {})
    return true
  }

  get data(): any {
    const data: any = {}
    const columns = this.model.source.columns()
    // BokehJS does not truncate a plain Array column when a stream into it
    // with a rollover arrives as a typed array, leaving stale rows at its end.
    const length = Math.min(...columns.map((col) => this.model.source.get_array(col).length))
    for (const column of columns) {
      let array = this.model.source.get_array(column)
      if (array.length > length) {
        array = array.slice(0, length)
      }
      if (this.model.schema[column] == "datetime" && array.includes(-9223372036854776)) {
        array = array.map((v) => v === -9223372036854776 ? null : v)
      }
      data[column] = array
    }
    return data
  }

  setData(): void {
    if (!this._loaded) {
      this._missed.data = true
      return
    }
    for (const col of this.model.source.columns()) {
      if (!(col in this.model.schema)) {
        return
      }
    }
    this.replace()
  }

  stream(): void {
    if (this._loaded) {
      this.replace()
    } else {
      this._missed.data = true
    }
  }

  patch(): void {
    if (this._loaded) {
      this.replace()
    } else {
      this._missed.data = true
    }
  }

  replace(): void {
    const data = this.data
    void this.enqueue(() => this.table?.replace(data))
  }
}

export namespace Perspective {
  export type Attrs = p.AttrsOf<Props>
  export type Props = HTMLBox.Props & {
    aggregates: p.Property<any>
    split_by: p.Property<any[] | null>
    columns: p.Property<any[] | null>
    columns_config: p.Property<any>
    expressions: p.Property<any>
    editable: p.Property<boolean | null>
    filters: p.Property<any[] | null>
    group_by: p.Property<any[] | null>
    plugin: p.Property<any>
    plugin_config: p.Property<any>
    selectable: p.Property<boolean | null>
    schema: p.Property<any>
    settings: p.Property<boolean>
    sort: p.Property<any[] | null>
    source: p.Property<ColumnDataSource>
    theme: p.Property<any>
    title: p.Property<string | null>
  }
}

export interface Perspective extends Perspective.Attrs { }

export class Perspective extends HTMLBox {
  declare properties: Perspective.Props

  constructor(attrs?: Partial<Perspective.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.perspective"

  static {
    this.prototype.default_view = PerspectiveView

    this.define<Perspective.Props>(({Any, List, Bool, Ref, Nullable, Str}) => ({
      aggregates:       [ Any,                              {} ],
      columns:          [ Nullable(List(Nullable(Str))),  null ],
      columns_config:   [ Any,                              {} ],
      expressions:      [ Any,                              {} ],
      split_by:         [ Nullable(List(Str)),            null ],
      editable:         [ Bool,                           true ],
      filters:          [ Nullable(List(Any)),            null ],
      group_by:         [ Nullable(List(Str)),            null ],
      plugin:           [ Str                                  ],
      plugin_config:    [ Any,                              {} ],
      selectable:       [ Bool,                           true ],
      settings:         [ Bool,                           true ],
      schema:           [ Any,                              {} ],
      sort:             [ Nullable(List(List(Str))),      null ],
      source:           [ Ref(ColumnDataSource)                ],
      theme:            [ Str,                           "pro" ],
      title:            [ Nullable(Str),                  null ],
    }))
  }
}
