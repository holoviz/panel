import type * as p from "@bokehjs/core/properties"
import {View} from "@bokehjs/core/view"
import {Model} from "@bokehjs/model"

export class LocationView extends View {
  declare model: Location

  _hash_listener: any
  _popstate_listener: any
  private _idle_ready = false
  private _idle_connected = false
  private _from_history = false
  private _flush_scheduled = false
  private _reload_pending = false
  private _pending = false

  override initialize(): void {
    super.initialize()

    const {pathname, search, hash, href, hostname, protocol, port} = window.location
    this.model.setv({pathname, search, hash, href, hostname, protocol, port})

    this._hash_listener = () => {
      this.model.hash = window.location.hash
    }
    window.addEventListener("hashchange", this._hash_listener)

    // Back and forward navigation moves between entries the app pushed,
    // so the model follows the URL without writing it back.
    this._popstate_listener = () => {
      this._from_history = true
      try {
        this.model.setv({
          pathname: window.location.pathname,
          search: window.location.search,
          hash: window.location.hash,
          href: window.location.href,
          navigation: this.model.navigation + 1,
        })
      } finally {
        this._from_history = false
      }
    }
    window.addEventListener("popstate", this._popstate_listener)

    this._has_finished = true
    this.notify_finished()
  }

  override connect_signals(): void {
    super.connect_signals()

    const {pathname, search, hash, reload} = this.model.properties
    this.on_change(pathname, () => this.update("pathname"))
    this.on_change(search, () => this.update("search"))
    this.on_change(hash, () => this.update("hash"))
    this.on_change(reload, () => this.update("reload"))
  }

  override remove(): void {
    super.remove()
    window.removeEventListener("hashchange", this._hash_listener)
    window.removeEventListener("popstate", this._popstate_listener)
  }

  private _ensure_idle_gate(): void {
    if (this._idle_connected) {
      return
    }
    this._idle_connected = true

    const doc = this.model.document as any
    if (doc.is_idle) {
      this._idle_ready = true
      return
    }

    this.connect(doc.idle, () => {
      this._idle_ready = true
      if (this._pending) {
        this._pending = false
        this._write_url(true)
      }
    })
  }

  get url(): string {
    return `${this.model.pathname}${this.model.search}${this.model.hash}`
  }

  // The URL resolved against the page, or null if it is on another
  // origin, e.g. a pathname starting with "//", which the browser reads
  // as the host.
  private _resolve(url: string): string | null {
    let resolved: URL
    try {
      resolved = new URL(url, window.location.href)
    } catch {
      console.warn(`Panel Location could not resolve the URL ${JSON.stringify(url)} against the page.`)
      return null
    }
    const {protocol, host} = window.location
    if (resolved.protocol !== protocol || resolved.host !== host) {
      console.warn(`Panel Location did not navigate to ${JSON.stringify(url)}, which is not on the origin of the page.`)
      return null
    }
    return resolved.href
  }

  private _push_url(url: string, replace: boolean): boolean {
    const resolved = this._resolve(url)
    if (resolved == null) {
      return false
    }
    try {
      if (replace) {
        window.history.replaceState({}, "", resolved)
      } else {
        window.history.pushState({}, "", resolved)
      }
    } catch (e) {
      console.warn(`Panel Location could not update the URL to ${JSON.stringify(url)}:`, e)
      return false
    }
    this.model.href = window.location.href
    return true
  }

  private _write_url(replace: boolean): void {
    const url = this.url
    const path_and_search = `${window.location.pathname}${window.location.search}`
    const current = url === path_and_search + window.location.hash
    if (this._reload_pending) {
      this._reload_pending = false
      if (current || this._push_url(url, replace)) {
        window.location.reload()
      }
      return
    }
    if (current) {
      return
    }
    if (!this.model.reload) {
      this._push_url(url, replace)
      return
    }

    // Clearing the fragment needs a trailing # to stay in the same document.
    const resolved = this._resolve(url === path_and_search ? `${url}#` : url)
    if (resolved == null) {
      return
    }
    if (replace) {
      window.location.replace(resolved)
    } else {
      window.location.href = resolved
    }
  }

  private _schedule_write(): void {
    // Until the document is idle the URL must not change, since relative
    // resource urls resolve against it. The state an app applies while
    // the page loads describes the page that was requested, so it then
    // replaces that page's history entry.
    if (!this.model.reload) {
      this._ensure_idle_gate()
      if (!this._idle_ready) {
        this._pending = true
        return
      }
    }
    // The URL fields and replace flag may arrive separately in one patch.
    if (this._flush_scheduled) {
      return
    }
    this._flush_scheduled = true
    queueMicrotask(() => {
      this._flush_scheduled = false
      if (!this.is_destroyed) {
        this._write_url(this.model.replace)
      }
    })
  }

  update(change: string): void {
    if (this._from_history) {
      return
    }

    if (change === "reload") {
      this._reload_pending = this.model.reload
      if (!this.model.reload) {
        return
      }
    }

    this._schedule_write()
  }
}

export namespace Location {
  export type Attrs = p.AttrsOf<Props>
  export type Props = Model.Props & {
    href: p.Property<string>
    hostname: p.Property<string>
    pathname: p.Property<string>
    protocol: p.Property<string>
    port: p.Property<string>
    search: p.Property<string>
    hash: p.Property<string>
    reload: p.Property<boolean>
    replace: p.Property<boolean>
    navigation: p.Property<number>
  }
}

export interface Location extends Location.Attrs { }

export class Location extends Model {
  declare properties: Location.Props

  static override __module__ = "panel.models.location"

  constructor(attrs?: Partial<Location.Attrs>) {
    super(attrs)
  }

  static {
    this.prototype.default_view = LocationView

    this.define<Location.Props>(({Bool, Int, Str}) => ({
      href:     [ Str,     "" ],
      hostname: [ Str,     "" ],
      pathname: [ Str,     "" ],
      protocol: [ Str,     "" ],
      port:     [ Str,     "" ],
      search:   [ Str,     "" ],
      hash:     [ Str,     "" ],
      reload:   [ Bool, false ],
      replace:  [ Bool, false ],
      navigation: [ Int, 0 ],
    }))
  }
}
