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
  const {config: defaults, ...settings} = clean(config)
  const result = {...defaults, ...settings}
  // jsPanel's default loaders insert the response as executable markup.
  for (const [key, url] of [["contentFetch", "resource"], ["contentAjax", "url"]]) {
    const option = result[key]
    if (!option) continue
    const request = typeof option === "string" ? {[url]: option} : option
    request.done = (response, target) => {
      const html = key === "contentAjax" ? response.responseText : response
      const fragment = DOMPurify.sanitize(html, {RETURN_DOM_FRAGMENT: true})
      target.content.replaceChildren(request.urlSelector ? fragment.querySelector(request.urlSelector) : fragment)
    }
    result[key] = request
  }
  return result
}

export function render({model, el, view}) {
  const content = document.createElement("div")
  content.className = "bk-root"
  Object.assign(content.style, {
    padding: "8px 30px 8px 8px", boxSizing: "border-box", height: "100%",
    display: "flex", flexDirection: "column",
  })
  let panel
  let updating = false
  let moved = false
  const observer = new ResizeObserver(() => {
    if (!moved && panel?.status === "normalized" && panel.options.position) {
      panel.reposition(panel.options.position)
    }
    view.schedule_layout()
  })
  observer.observe(content)
  observer.observe(el)

  function mount() {
    const children = model.get_child("objects")
    const wrappers = children.map((child, i) => {
      if (child.parentElement?.parentElement === content) return child.parentElement
      const item = document.createElement("div")
      if (["stretch_both", "stretch_height"].includes(model.objects[i].sizing_mode)) {
        item.style.flex = "1 1 0"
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
    }
  }

  function sync() {
    if (!updating && this === panel && model.status !== this.status) model.status = this.status
  }

  function applyColors() {
    if (panel.parentElement === el) return
    // Free windows don't inherit the design variables from the shadow root.
    const styles = getComputedStyle(el)
    panel.content.style.backgroundColor ||= styles.getPropertyValue("--design-background-color") || styles.getPropertyValue("--panel-background-color")
    panel.content.style.color ||= styles.getPropertyValue("--design-background-text-color") || styles.getPropertyValue("--panel-on-background-color")
  }

  function create() {
    const config = options(model.config)
    panel = jsPanel.create({
      headerTitle: clean(model._title), content, theme: model.theme,
      container: model.contained ? el : "window", position: position(),
      contentSize: `${model.width ?? "auto"} ${model.height ?? "auto"}`,
      ...config, onstatuschange: sync, onclosed: sync,
    })
    applyColors()
    // An empty title would otherwise leave no draggable area.
    panel.titlebar.style.minHeight = "1em"
    moved = false
    panel.addEventListener("pointerdown", markMoved)
    const size = config.panelSize
    if (model.height == null && (typeof size === "object" ? size?.height == null : size == null)) {
      panel.style.height = ""
      panel.currentData.height = "auto"
    }
  }

  function markMoved(event) {
    if (event.target.closest(".jsPanel-titlebar, .jsPanel-headerlogo, .jsPanel-ftr, .jsPanel-resizeit-handle")) moved = true
  }

  function dispose() {
    if (!panel) return
    panel.removeEventListener("pointerdown", markMoved)
    panel.options.onstatuschange = panel.options.onclosed = null
    panel.options.content = null
    panel.options.animateOut = false
    panel.close()
    content.remove()
    panel = null
  }

  function status() {
    if (model.status === "closed") {
      dispose()
      return
    }
    if (!panel) create()
    if (panel.status === model.status) return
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

  mount()
  status()
  model.on("objects", mount)
  model.on("status", status)
  model.on("_title", () => {
    if (model.config.headerTitle == null) panel?.setHeaderTitle(clean(model._title))
  })
  model.on("theme", () => {
    if (!panel || model.config.theme != null) return
    panel.setTheme(model.theme)
    applyColors()
  })
  model.on(["position", "offsetx", "offsety"], () => {
    if (!panel || model.config.position != null) return
    moved = false
    panel.options.position = position()
    if (panel.status === "normalized") panel.reposition()
  })
  model.on(["config", "contained"], () => {
    dispose()
    status()
  })
  model.on("remove", () => {
    observer.disconnect()
    dispose()
  })
}
