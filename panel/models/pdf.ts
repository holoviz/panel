import type * as p from "@bokehjs/core/properties"
import {Markup} from "@bokehjs/models/widgets/markup"
import {PanelMarkupView} from "./layout"
import {html_decode} from "./html"

export class PDFView extends PanelMarkupView {
  declare model: PDF

  private _object_url: string | null = null

  override connect_signals(): void {
    super.connect_signals()
    const {text, width, height, embed, start_page} = this.model.properties
    this.on_change([text, width, height, embed, start_page], () => { this.update() })
  }

  override render(): void {
    super.render()
    this.update()
  }

  override remove(): void {
    super.remove()
    this._revoke_object_url()
  }

  private _revoke_object_url(): void {
    if (this._object_url != null) {
      URL.revokeObjectURL(this._object_url)
      this._object_url = null
    }
  }

  update(): void {
    if (this.container == null) {
      return
    }
    const {embed, text, start_page} = this.model
    let url: string | null = null
    if (!embed) {
      this.container.innerHTML = html_decode(text) || ""
    } else if (!text || text.startsWith("<") || text.startsWith("&")) {
      // Clearing the pane or switching from a URL can leave HTML instead of base64.
      this.container.replaceChildren()
    } else {
      url = URL.createObjectURL(this.convert_base64_to_blob())
      this.container.innerHTML = `<embed src="${url}#page=${start_page}" type="application/pdf" width="100%" height="100%"></embed>`
    }
    this._revoke_object_url()
    this._object_url = url
  }

  protected convert_base64_to_blob(): Blob {
    const byte_characters = atob(this.model.text)
    const slice_size = 512
    const byte_arrays = []
    for (let offset = 0; offset < byte_characters.length; offset += slice_size) {
      const slice = byte_characters.slice(offset, offset + slice_size)
      const byte_numbers = new Uint8Array(slice.length)
      for (let i = 0; i < slice.length; i++) {
        byte_numbers[i] = slice.charCodeAt(i)
      }
      byte_arrays.push(byte_numbers)
    }
    return new Blob(byte_arrays, {type: "application/pdf"})
  }
}

export namespace PDF {
  export type Attrs = p.AttrsOf<Props>

  export type Props = Markup.Props & {
    embed: p.Property<boolean>
    start_page: p.Property<number>
  }
}

export interface PDF extends PDF.Attrs {}

export class PDF extends Markup {
  declare properties: PDF.Props

  constructor(attrs?: Partial<PDF.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.markup"
  static {
    this.prototype.default_view = PDFView
    this.define<PDF.Props>(({Int, Bool}) => ({
      embed: [Bool, false],
      start_page: [Int, 1],
    }))
  }
}
