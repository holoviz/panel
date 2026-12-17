import {ClientConnection} from "@bokehjs/client/connection"

// BokehJS 3.10 suppresses connection_lost and retries for the rest of the
// document's lifetime after beforeunload, even for an attachment response.
let resume_at: number | null = null
window.addEventListener("beforeunload", () => {
  // Firefox closes sockets before the response arrives. Give a real navigation
  // time to fire pagehide without delaying later disconnects and retries.
  resume_at = performance.now() + 1000
})
window.addEventListener("pagehide", () => { resume_at = null })

/* eslint-disable dot-notation -- BokehJS marks its close and retry hooks as non-public. */
const on_close = ClientConnection.prototype["_on_close"]
ClientConnection.prototype["_on_close"] = function(event, reject) {
  on_close.call(this, event, reject)
  if (resume_at == null || this.closed_permanently || this.session == null) {
    return
  }

  setTimeout(() => {
    if (resume_at != null && !this.closed_permanently && this.socket == null) {
      this["_schedule_reconnect"](this["_reconnect_delay"]())
    }
  }, Math.max(0, resume_at - performance.now()))
}
