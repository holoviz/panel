export function render({model, el}) {
  const style = document.createElement('style')
  style.textContent = `
    .debugger-buttons {display:flex}
    button {width:25px;height:25px;padding:0;background:black;color:white;cursor:pointer}
    .clear_btn:hover span {display:none}
    .clear_btn:hover:before {content:'☑'}
  `
  function button(label, icon, click) {
    const btn = document.createElement('button')
    btn.type = 'button'
    btn.title = label
    btn.setAttribute('aria-label', label)
    const span = document.createElement('span')
    span.textContent = icon
    btn.append(span)
    btn.onclick = click
    return btn
  }
  const clear = button('Acknowledge logs and clear', '☐', () => model.clears++)
  clear.className = 'clear_btn'
  const save = button('Save logs', '💾', () => {
    const link = document.createElement('a')
    link.download = model.debug_name + '.txt'
    const blob = new Blob([model.terminal_output], {type: 'text/plain;charset=utf-8'})
    link.href = URL.createObjectURL(blob)
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 0)
  })
  el.append(style, clear, save)
}
