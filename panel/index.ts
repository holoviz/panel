import * as Panel from "./models"
export {Panel}
export type {AnyWidgetModel, ChildHandle, ChildOptions, ChildPlacement, ComponentHost, ComponentLayout, ComponentModel, ReactComponentModel, Unsubscribe} from "./models/component_host"
export {serializeEvent} from "./models/event-to-object"

import {register_models} from "@bokehjs/base"
register_models(Panel as any)
