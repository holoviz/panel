import {TextAreaInput as PnTextAreaInput, TextAreaInputView as PnTextAreaInputView} from "./textarea_input"
import type * as p from "@bokehjs/core/properties"
import {ModelEvent} from "@bokehjs/core/bokeh_events"
import type {Attrs} from "@bokehjs/core/types"

export class ChatMessageEvent extends ModelEvent {
  constructor(readonly value: string) {
    super()
  }

  override get event_values(): Attrs {
    return {model: this.origin, value: this.value}
  }

  static {
    this.prototype.event_name = "chat_message_event"
  }
}

export class ChatAreaInputView extends PnTextAreaInputView {
  declare model: ChatAreaInput

  override connect_signals(): void {
    super.connect_signals()

    const {value_input} = this.model.properties
    this.on_change(value_input, () => this.update_rows())
  }

  protected _history: string[] = []
  protected _history_index: number | null = null

  protected _recall(index: number | null): void {
    this._history_index = index
    const value = index == null ? "" : this._history[index]
    this.model.value_input = value
    this.input_el.value = value
    this.input_el.setSelectionRange(value.length, value.length)
    this.update_rows()
  }

  protected _navigate_history(event: KeyboardEvent): void {
    if (event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) {
      return
    }
    const {value, selectionStart, selectionEnd} = this.input_el
    if (selectionStart !== selectionEnd) {
      return
    }
    // Arrows move the caret between lines unless it is already on the first/last line
    if (event.key === "ArrowUp" && value.slice(0, selectionStart).includes("\n")) {
      return
    }
    if (event.key === "ArrowDown" && value.slice(selectionEnd).includes("\n")) {
      return
    }
    // A cleared input always restarts from the newest message
    const index = value === "" ? null : this._history_index
    const unchanged = index != null && value === this._history[index]
    if (event.key === "ArrowUp" && this._history.length > 0 && (value === "" || unchanged)) {
      this._recall(index == null ? this._history.length - 1 : Math.max(index - 1, 0))
      event.preventDefault()
    } else if (event.key === "ArrowDown" && unchanged) {
      this._recall(index + 1 < this._history.length ? index + 1 : null)
      event.preventDefault()
    }
  }

  override render(): void {
    super.render()

    // input_el is recreated on every render, so listeners on it do not pile up on rerender
    this.input_el.addEventListener("keydown", (event) => {
      if (event.isComposing) {
        return
      }
      if (event.key === "Enter") {
        if (!event.shiftKey && (event.ctrlKey != this.model.enter_sends)) {
          if (!this.model.disabled_enter) {
            const value = this.model.value_input
            this.model.trigger_event(new ChatMessageEvent(value))
            this.model.value_input = ""
            if (value !== "" && value !== this._history[this._history.length - 1]) {
              this._history.push(value)
            }
            this._history_index = null
          }
          event.preventDefault()
        } else if (event.ctrlKey && this.model.enter_sends) {
          this.model.value_input += "\n"
          event.preventDefault()
        }
      } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
        this._navigate_history(event)
      }
    })
  }
}

export namespace ChatAreaInput {
  export type Attrs = p.AttrsOf<Props>
  export type Props = PnTextAreaInput.Props & {
    disabled_enter: p.Property<boolean>
    enter_sends: p.Property<boolean>
  }
}

export interface ChatAreaInput extends ChatAreaInput.Attrs { }

export class ChatAreaInput extends PnTextAreaInput {
  declare: ChatAreaInput.Props

  constructor(attrs?: Partial<ChatAreaInput.Attrs>) {
    super(attrs)
  }

  static override __module__ = "panel.models.chatarea_input"

  static {
    this.prototype.default_view = ChatAreaInputView
    this.define<ChatAreaInput.Props>(({Bool}) => {
      return {
        disabled_enter: [ Bool, false ],
        enter_sends: [ Bool, true ],
      }
    })
  }
}
