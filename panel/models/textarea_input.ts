import {TextAreaInput as BkTextAreaInput, TextAreaInputView as BkTextAreaInputView} from "@bokehjs/models/widgets/textarea_input"
import type * as p from "@bokehjs/core/properties"

export class TextAreaInputView extends BkTextAreaInputView {
  declare model: TextAreaInput
  protected _restore_pending: boolean = false
  protected _updating_value_input: boolean = false

  override initialize(): void {
    super.initialize()
    this._restore_pending = this.model.restore_value_input
  }

  override connect_signals(): void {
    super.connect_signals()

    const {value, value_input, max_rows} = this.model.properties

    this.on_change([max_rows, value], () => this.update_rows())
    this.on_change(value, () => {
      this._restore_pending = false
      this.model.restore_value_input = false
    })
    this.on_change(value_input, () => {
      if (!this._updating_value_input) {
        this._restore_pending = false
        this.model.restore_value_input = false
      }
    })
  }

  update_rows(): void {
    if (!this.model.auto_grow) {
      return
    }

    // Use this.el directly to access the textarea element
    const textarea = this.input_el
    const textLines = textarea.value.split("\n")
    const numRows = Math.max(textLines.length, this.model.rows, 1)
    textarea.rows = Math.min(numRows, this.model.max_rows || Infinity)
  }

  override render(): void {
    super.render()
    if (this._restore_pending) {
      this.input_el.value = this.model.value_input
    }
    this.update_rows()
    this.el.addEventListener("input", () => {
      this.update_rows()
    })
    this.input_el.addEventListener("blur", () => this._commit_restored_value())
  }

  override change_input(): void {
    this._restore_pending = false
    super.change_input()
  }

  override change_input_value(): void {
    const unchanged = this.model.value_input === this.input_el.value
    this._updating_value_input = true
    try {
      super.change_input_value()
    } finally {
      this._updating_value_input = false
    }
    if (unchanged && !this.model.restore_value_input) {
      this.model.restore_value_input = true
    }
  }

  protected _commit_restored_value(): void {
    if (this._restore_pending) {
      this._restore_pending = false
      this.change_input()
    }
  }
}

export namespace TextAreaInput {
  export type Attrs = p.AttrsOf<Props>
  export type Props = BkTextAreaInput.Props & {
    auto_grow: p.Property<boolean>
    max_rows: p.Property<number | null>
    restore_value_input: p.Property<boolean>
  }
}

export interface TextAreaInput extends TextAreaInput.Attrs { }

export class TextAreaInput extends BkTextAreaInput {
  declare properties: TextAreaInput.Props

  constructor(attrs?: Partial<TextAreaInput.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.widgets"

  static {
    this.prototype.default_view = TextAreaInputView

    this.define<TextAreaInput.Props>(({Bool, Int, Nullable}) => ({
      auto_grow: [ Bool,       false ],
      max_rows:  [ Nullable(Int),  null ],
      restore_value_input: [ Bool, false ],
    }))
  }
}
