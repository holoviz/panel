import DOMPurify from "dompurify"
import {jsPanel} from "jspanel4"

// jsPanel accepts HTML even in nested options such as headerControls.add.
function clean(value) {
  if (Array.isArray(value)) return value.map(clean)
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, clean(item)]))
  }
  return typeof value === "string" && value.includes("<") ? DOMPurify.sanitize(value) : value
}

function options(config) {
  let result = clean(config)
  // Resolve all defaults before installing the sanitized content loaders.
  while (result.config && typeof result.config === "object") {
    const {config: defaults, ...settings} = result
    result = {...defaults, ...settings}
  }
  delete result.config
  // jsPanel's default loaders insert the response as executable markup.
  for (const [key, url] of [["contentFetch", "resource"], ["contentAjax", "url"]]) {
    const option = result[key]
    if (!option) continue
    const request = typeof option === "string" ? {[url]: option} : option
    if (key === "contentAjax") {
      // jsPanel parses the selector on a private copy of the request.
      request.urlSelector ??= request.url?.trim().split(/\s+/).slice(1).join(" ")
    }
    request.done = (response, target) => {
      const html = key === "contentAjax" ? response.responseText : response
      const fragment = DOMPurify.sanitize(html, {RETURN_DOM_FRAGMENT: true})
      const node = request.urlSelector ? fragment.querySelector(request.urlSelector) : fragment
      if (node) target.content.replaceChildren(node)
      else target.content.replaceChildren()
    }
    result[key] = request
  }
  return result
}

function activateControl(event) {
  // jsPanel listens for pointerup, but keyboard activation only fires click.
  const button = event.target.closest(".jsPanel-btn")
  if (button && event.detail === 0) button.dispatchEvent(new PointerEvent("pointerup"))
}

export function render({model, host, view}) {
  const {content_el: el, host_el} = host
  const content = document.createElement("div")
  content.className = "bk-root"
  Object.assign(content.style, {
    padding: "8px 30px 8px 8px", boxSizing: "border-box", height: "100%",
    display: "flex", flexDirection: "column",
  })
  let panel, config
  let updating = false
  let moved = false
  let pendingSize = false
  const observer = new ResizeObserver(() => {
    layout()
    view.schedule_layout()
  })
  observer.observe(content)
  observer.observe(el)

  function layout() {
    if (panel?.status === "normalized") saveSize()
    else if (panel?.status !== "smallified") return
    if (!moved && panel.options.position) panel.reposition()
  }

  function saveSize() {
    if (panel.parentElement === el) {
      // Embedded roots can also have an auto-sized containing block.
      const parent = host.parent?.layout
      const mode = parent?.sizing_mode ?? ""
      const rect = panel.getBoundingClientRect()
      for (const axis of ["width", "height"]) {
        const fixed = parent?.[axis] != null || mode.endsWith(axis) || mode.endsWith("both")
        const size = fixed ? 0 : Math.ceil(rect[axis])
        host_el.style.setProperty(`--float-${axis}`, `${size}px`)
      }
    }
    panel.saveCurrentDimensions()
    if (!panel.style.height || panel.style.height === "auto") panel.currentData.height = "auto"
  }

  function mount() {
    const children = host.render_children("objects")
    const handles = host.children("objects")
    const wrappers = children.map((child, i) => {
      if (child.parentElement?.parentElement === content) return child.parentElement
      const item = document.createElement("div")
      if (["stretch_both", "stretch_height", "scale_both", "scale_height"].includes(handles[i].layout.sizing_mode)) {
        item.style.flex = "1 1 auto"
        item.style.minHeight = "0"
      }
      item.append(child)
      return item
    })
    content.replaceChildren(...wrappers)
  }

  function position() {
    return {
      at: model.position, my: model.position,
      offsetX: model.offsetx, offsetY: model.offsety,
      ...(model.contained ? {minLeft: "0px", minTop: "0px"} : {}),
    }
  }

  function contentSize() {
    return `${model.width ?? "auto"} ${model.height ?? "auto"}`
  }

  function resize() {
    if (!panel || config.panelSize || config.contentSize) return
    pendingSize = panel.status !== "normalized"
    if (pendingSize) return
    panel.options.contentSize = contentSize()
    panel.style.height = ""
    panel.setSize()
    layout()
  }

  function sync() {
    if (this !== panel) return
    host_el.toggleAttribute("data-minimized", this.status === "minimized")
    // Keep jsPanel's margins without freezing the container size in pixels.
    if (this.status === "maximized") {
      const [top, right, bottom, left] = jsPanel.pOcontainment(this.options.maximizedMargin)
      this.style.width = `calc(100% - ${left}px - ${right}px)`
      this.style.height = `calc(100% - ${top}px - ${bottom}px)`
    }
    if (pendingSize && this.status === "normalized") resize()
    if (!updating && model.status !== this.status) model.status = this.status
  }

  function applyColors() {
    if (panel.parentElement === el) return
    // Free windows don't inherit the design variables from the shadow root.
    const styles = getComputedStyle(el)
    panel.content.style.backgroundColor ||= styles.getPropertyValue("--design-background-color") || styles.getPropertyValue("--panel-background-color")
    panel.content.style.color ||= styles.getPropertyValue("--design-background-text-color") || styles.getPropertyValue("--panel-on-background-color")
  }

  function create() {
    panel = jsPanel.create({
      headerTitle: clean(model._title), content, theme: model.theme,
      container: model.contained ? el : "window", position: position(),
      contentSize: contentSize(), ...config, onstatuschange: sync, onclosed: sync,
      onbeforemaximize() {
        // jsPanel measures its container before firing onstatuschange.
        host_el.removeAttribute("data-minimized")
        return true
      },
      onminimized() {
        document.getElementById(`${this.id}-min`)?.addEventListener("click", activateControl)
      },
    })
    if (!panel) return
    observer.observe(panel)
    if (panel.parentElement === document.body) window.addEventListener("resize", layout)
    panel.controlbar.addEventListener("click", activateControl)
    applyColors()
    // An empty title would otherwise leave no draggable area.
    panel.titlebar.style.minHeight = "1em"
    moved = false
    pendingSize = false
    // jsPanel stops propagation on the resize handles.
    panel.addEventListener("pointerdown", markMoved, true)
    layout()
  }

  function markMoved(event) {
    if (event.target.closest(".jsPanel-titlebar, .jsPanel-headerlogo, .jsPanel-ftr, .jsPanel-resizeit-handle")) moved = true
  }

  function dispose() {
    if (!panel) return
    observer.unobserve(panel)
    window.removeEventListener("resize", layout)
    host_el.removeAttribute("data-minimized")
    host_el.style.removeProperty("--float-width")
    host_el.style.removeProperty("--float-height")
    panel.controlbar.removeEventListener("click", activateControl)
    panel.removeEventListener("pointerdown", markMoved, true)
    panel.options.onstatuschange = panel.options.onclosed = null
    panel.options.content = null
    panel.options.animateOut = false
    panel.close()
    content.remove()
    panel = null
  }

  function status() {
    if (view.is_destroyed || !view.stylesheets_settled) return
    if (model.status === "closed") {
      dispose()
      return
    }
    if (!panel) create()
    if (!panel || panel.status === model.status) return
    // The intermediate maximize/normalize must not overwrite the requested status.
    updating = true
    switch (model.status) {
      case "normalized": panel.normalize(); break
      case "maximized": panel.maximize(); break
      case "minimized": panel.minimize(); break
      case "smallified": panel.normalize().smallify(); break
      case "smallifiedmax": panel.maximize().smallify(); break
    }
    updating = false
  }

  function configure() {
    dispose()
    // jsPanel must measure the normalized window before applying its initial status.
    const {setStatus, ...settings} = options(model.config)
    config = settings
    if (["normalized", "minimized", "maximized", "smallified", "smallifiedmax", "closed"].includes(setStatus)) {
      model.status = setStatus
    }
    status()
  }

  // jsPanel measures both the header and the restore size when applying a status.
  view.style_redraw = status
  view.watch_stylesheets()
  mount()
  configure()
  model.on("objects", mount)
  model.on("status", status)
  model.on(["width", "height"], resize)
  model.on("_title", () => {
    if (panel && config.headerTitle == null) panel.setHeaderTitle(clean(model._title))
  })
  model.on("theme", () => {
    if (!panel || config.theme != null) return
    panel.setTheme(model.theme)
    applyColors()
  })
  model.on(["position", "offsetx", "offsety"], () => {
    if (!panel || config.position != null) return
    moved = false
    panel.options.position = position()
    layout()
  })
  model.on("config", configure)
  model.on("contained", () => {
    dispose()
    status()
  })
  model.on("remove", () => {
    observer.disconnect()
    dispose()
  })
}
