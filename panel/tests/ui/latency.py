"""Reproduce races in tests using the Playwright page fixture.

    pytest panel/tests/ui --ui -p panel.tests.ui.latency --ui-delay=both --force-reruns=0

The delays run in the page, not on the network. Navigation discards pending
sends, and close events can overtake delayed messages.
"""

import pytest


def pytest_addoption(parser):
    parser.addoption(
        '--ui-delay', choices=['browser', 'server', 'both', 'frames'],
        help='Delay WebSocket messages to the browser, server or both by 300 ms, '
             'or delay animation frames by 60 ms.',
    )


@pytest.fixture(autouse=True)
def _delay(request):
    delay = request.config.getoption('--ui-delay')
    if not delay or 'page' not in request.fixturenames:
        return
    page = request.getfixturevalue('page')
    if delay == 'frames':
        page.add_init_script("""(() => {
          const raf = window.requestAnimationFrame.bind(window)
          const cancel = window.cancelAnimationFrame.bind(window)
          const frames = new Map()
          window.requestAnimationFrame = callback => {
            const id = setTimeout(() => {
              frames.set(id, raf(time => {
                frames.delete(id)
                callback(time)
              }))
            }, 60)
            return id
          }
          window.cancelAnimationFrame = id => {
            clearTimeout(id)
            if (frames.has(id)) cancel(frames.get(id))
            frames.delete(id)
          }
        })()""")
    else:
        page.add_init_script("""(() => {
          const direction = 'DIRECTION'
          window.WebSocket = class extends WebSocket {
            constructor(...args) {
              super(...args)
              if (direction === 'server') return
              this.addEventListener('message', event => {
                if (!event.isTrusted) return
                event.stopImmediatePropagation()
                setTimeout(() => this.dispatchEvent(new MessageEvent('message', event)), 300)
              })
            }
            send(data) {
              if (direction === 'browser' || this.readyState !== WebSocket.OPEN) return super.send(data)
              const copy = typeof data === 'string' ? data : structuredClone(data)
              setTimeout(() => {
                if (this.readyState === WebSocket.OPEN) super.send(copy)
              }, 300)
            }
          }
        })()""".replace('DIRECTION', delay))
