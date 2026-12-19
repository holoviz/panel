import {ClientConnection} from "@bokehjs/client/connection"

// BokehJS 3.10 suppresses connection_lost and retries for the rest of the
// document's lifetime after beforeunload, even for an attachment response.
let resume_at: number | "cached" | null = null
window.addEventListener("beforeunload", () => {
  // Firefox closes sockets before the response arrives. Give pagehide time to fire.
  resume_at = performance.now() + 5000
})
window.addEventListener("pagehide", (event) => {
  resume_at = event.persisted ? "cached" : null
})
window.addEventListener("pageshow", (event) => {
  if (event.persisted) {
    resume_at = performance.now()
  }
})

/* eslint-disable dot-notation -- BokehJS marks its close and retry hooks as non-public. */
// Defer to BokehJS when its own close handler already scheduled recovery.
const pending = new WeakSet<ClientConnection>()
const schedule_reconnect = ClientConnection.prototype["_schedule_reconnect"]
ClientConnection.prototype["_schedule_reconnect"] = function(delay) {
  pending.delete(this)
  schedule_reconnect.call(this, delay)
}

const on_close = ClientConnection.prototype["_on_close"]
ClientConnection.prototype["_on_close"] = function(event, reject) {
  pending.add(this)
  on_close.call(this, event, reject)
  if (!pending.delete(this) || resume_at == null || this.session == null) {
    return
  }

  const silent = resume_at != "cached" && performance.now() < resume_at && this.session.document.config.reconnect_session
  const recover = () => {
    if (resume_at == null || this.closed_permanently || this.socket != null) {
      return
    }
    if (resume_at == "cached") {
      window.addEventListener("pageshow", recover, {once: true})
      return
    }
    const remaining = resume_at - performance.now()
    if (remaining > 0) {
      setTimeout(recover, remaining)
    } else if (silent) {
      reconnect_silently(this)
    } else {
      this["_schedule_reconnect"](this["_reconnect_delay"]())
    }
  }
  recover()
}

function reconnect_silently(connection: ClientConnection): void {
  // ClientReconnected would notify both the outgoing page and server-side listeners.
  const attempt = connection.connect()
  const {socket} = connection
  void attempt.catch(() => {
    if (socket != null) {
      // A failed handshake or document pull must go through normal close handling.
      socket.close()
    } else {
      connection["_schedule_reconnect"](connection["_reconnect_delay"]())
    }
  })
}
