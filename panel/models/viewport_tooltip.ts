import type {StyleSheetLike} from "@bokehjs/core/dom"
import {Tooltip, TooltipView} from "@bokehjs/models/ui/tooltip"

type Placement = {
  position: "right" | "left" | "bottom" | "top"
  width: number
  height: number
}

class ViewportTooltipView extends TooltipView {
  private _rendered = false
  private readonly _on_resize = () => {
    if (this.model.visible) {
      this._reposition()
    }
  }

  override connect_signals(): void {
    super.connect_signals()
    window.addEventListener("resize", this._on_resize)
  }

  override disconnect_signals(): void {
    window.removeEventListener("resize", this._on_resize)
    super.disconnect_signals()
  }

  override stylesheets(): StyleSheetLike[] {
    return [...super.stylesheets(), ":host { box-sizing: border-box; overflow-wrap: anywhere; }"]
  }

  override render(): void {
    super.render()
    this._rendered = true
  }

  protected override _reposition(): void {
    const preferred = this.model.position
    if (!this.model.visible || preferred == null || !this._rendered) {
      super._reposition()
      return
    }

    const {style} = this.el
    style.maxWidth = ""
    style.maxHeight = ""
    style.overflow = ""
    style.pointerEvents = ""
    this.arrow_el.style.visibility = ""
    super._reposition()

    const {clientWidth: width, clientHeight: height} = document.documentElement
    const target = this.target.getBoundingClientRect()
    const natural_size = this.el.getBoundingClientRect()
    const tooltip_style = getComputedStyle(this.el)
    const gap_x = parseFloat(tooltip_style.getPropertyValue("--tooltip-arrow-width"))
    const gap_y = parseFloat(tooltip_style.getPropertyValue("--tooltip-arrow-height"))
    const candidates: Placement[] = [
      {position: "right", width: Math.min(width, width - target.right - gap_x), height},
      {position: "left", width: Math.min(width, target.left - gap_x), height},
      {position: "bottom", width, height: Math.min(height, height - target.bottom - gap_y)},
      {position: "top", width, height: Math.min(height, target.top - gap_y)},
    ]
    const fits = (size: DOMRect, area: Placement) => size.width <= area.width && size.height <= area.height
    let placement = candidates.find((area) => fits(natural_size, area))
    const needs_resize = placement == null
    if (needs_resize) {
      placement = candidates.find((area) => {
        if (area.width <= 0 || area.width >= natural_size.width || area.height < natural_size.height) {
          return false
        }
        style.maxWidth = `${area.width}px`
        return fits(this.el.getBoundingClientRect(), area)
      })
    }
    if (placement == null) {
      style.maxWidth = `${Math.min(natural_size.width, width)}px`
      style.maxHeight = `${height}px`
      style.overflow = "auto"
      this.arrow_el.style.visibility = "hidden"
      if (!this.model.closable) {
        // Keep an overlapping hover tooltip from triggering mouseleave on its widget.
        style.pointerEvents = "none"
      }
    }

    const position = placement?.position ?? preferred
    if (position !== preferred) {
      // Keep the model's preferred anchor while reusing Bokeh's arrow placement.
      this.model.setv({position}, {silent: true})
      try {
        super._reposition()
      } finally {
        this.model.setv({position: preferred}, {silent: true})
      }
    } else if (needs_resize) {
      super._reposition()
    }

    const bounds = this.el.getBoundingClientRect()
    const left = Math.max(0, Math.min(bounds.left, width - bounds.width))
    const top = Math.max(0, Math.min(bounds.top, height - bounds.height))
    if (left !== bounds.left || top !== bounds.top) {
      style.left = `${left}px`
      style.top = `${top}px`
      this.update_bbox()
    }
  }
}

export class ViewportTooltip extends Tooltip {
  static override __module__ = "panel.models.tooltip"

  static {
    this.prototype.default_view = ViewportTooltipView
  }
}
