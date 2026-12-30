import {AutocompleteInput as BkAutocompleteInput, AutocompleteInputView as BkAutocompleteInputView} from "@bokehjs/models/widgets/autocomplete_input"
import {PasswordInput as BkPasswordInput, PasswordInputView as BkPasswordInputView} from "@bokehjs/models/widgets/password_input"
import {TextInput as BkTextInput, TextInputView as BkTextInputView} from "@bokehjs/models/widgets/text_input"
import type * as p from "@bokehjs/core/properties"
import {ModelEvent} from "@bokehjs/core/bokeh_events"
import type {Attrs} from "@bokehjs/core/types"

export class EnterEvent extends ModelEvent {
  constructor(readonly value_input: string) {
    super()
  }

  protected override get event_values(): Attrs {
    return {model: this.origin, value_input: this.value_input}
  }

  static {
    this.prototype.event_name = "enter-pressed"
  }
}

export class TextInputView extends BkTextInputView {
  declare model: TextInput
  protected _restore_pending: boolean = false
  protected _updating_value_input: boolean = false

  override initialize(): void {
    super.initialize()
    this._restore_pending = this.model.restore_value_input
  }

  override connect_signals(): void {
    super.connect_signals()
    this.on_change(this.model.properties.value, () => {
      this._restore_pending = false
      this.model.restore_value_input = false
    })
    this.on_change(this.model.properties.value_input, () => {
      if (!this._updating_value_input) {
        this._restore_pending = false
        this.model.restore_value_input = false
      }
    })
  }

  override render(): void {
    super.render()
    if (this._restore_pending) {
      this.input_el.value = this.model.value_input
    }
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

  override _keyup(event: KeyboardEvent): void {
    super._keyup(event)
    if (event.key == "Enter") {
      const {value_input} = this.model
      this.model.trigger_event(new EnterEvent(value_input))
    }
  }
}

export namespace TextInput {
  export type Attrs = p.AttrsOf<Props>
  export type Props = BkTextInput.Props & {
    restore_value_input: p.Property<boolean>
  }
}

export interface TextInput extends TextInput.Attrs { }

export class TextInput extends BkTextInput {
  declare properties: TextInput.Props

  constructor(attrs?: Partial<TextInput.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.widgets"

  static {
    this.prototype.default_view = TextInputView

    this.define<TextInput.Props>(({Bool}) => ({
      restore_value_input: [Bool, false],
    }))
  }
}

export class PasswordInputView extends BkPasswordInputView {
  declare model: PasswordInput
  protected _restore_pending: boolean = false
  protected _updating_value_input: boolean = false

  override initialize(): void {
    super.initialize()
    this._restore_pending = this.model.restore_value_input
  }

  override connect_signals(): void {
    super.connect_signals()
    this.on_change(this.model.properties.value, () => {
      this._restore_pending = false
      this.model.restore_value_input = false
    })
    this.on_change(this.model.properties.value_input, () => {
      if (!this._updating_value_input) {
        this._restore_pending = false
        this.model.restore_value_input = false
      }
    })
  }

  override render(): void {
    super.render()
    if (this._restore_pending) {
      this.input_el.value = this.model.value_input
    }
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

export namespace PasswordInput {
  export type Attrs = p.AttrsOf<Props>
  export type Props = BkPasswordInput.Props & {
    restore_value_input: p.Property<boolean>
  }
}

export interface PasswordInput extends PasswordInput.Attrs { }

export class PasswordInput extends BkPasswordInput {
  declare properties: PasswordInput.Props

  constructor(attrs?: Partial<PasswordInput.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.widgets"

  static {
    this.prototype.default_view = PasswordInputView

    this.define<PasswordInput.Props>(({Bool}) => ({
      restore_value_input: [Bool, false],
    }))
  }
}

export class AutocompleteInputView extends BkAutocompleteInputView {
  declare model: AutocompleteInput
  protected _restore_pending: boolean = false
  protected _updating_value_input: boolean = false

  override initialize(): void {
    super.initialize()
    this._restore_pending = this.model.restore_value_input
  }

  override connect_signals(): void {
    super.connect_signals()
    this.on_change(this.model.properties.value, () => {
      this._restore_pending = false
      this.model.restore_value_input = false
    })
    this.on_change(this.model.properties.value_input, () => {
      if (!this._updating_value_input) {
        this._restore_pending = false
        this.model.restore_value_input = false
      }
    })
  }

  override render(): void {
    super.render()
    if (this._restore_pending) {
      this.input_el.value = this.model.value_input
    }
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
      if (!this.model.restrict) {
        this.model.value = this.input_el.value
      }
    }
  }
}

export namespace AutocompleteInput {
  export type Attrs = p.AttrsOf<Props>
  export type Props = BkAutocompleteInput.Props & {
    restore_value_input: p.Property<boolean>
  }
}

export interface AutocompleteInput extends AutocompleteInput.Attrs { }

export class AutocompleteInput extends BkAutocompleteInput {
  declare properties: AutocompleteInput.Props

  constructor(attrs?: Partial<AutocompleteInput.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.widgets"

  static {
    this.prototype.default_view = AutocompleteInputView

    this.define<AutocompleteInput.Props>(({Bool}) => ({
      restore_value_input: [Bool, false],
    }))
  }
}
