from __future__ import annotations

import shutil
import typing as t

if t.TYPE_CHECKING:
    from pathlib import Path


def prepare_bundle(modules: Path, dist: Path) -> None:
    dist.mkdir(exist_ok=True, parents=True)
    # Prefer CommonJS even in notebooks where RequireJS defines a global define().
    theme = modules / 'echarts/theme/v5.js'
    code = theme.read_text(encoding='utf-8')
    if not code.startswith('var define;'):
        theme.write_text('var define;\n' + code, encoding='utf-8')
    # Shadow DOM retargets a captured drag to the host at document level.
    # zrender then delivers each move twice, zeroing OrbitControl's velocity.
    proxy = modules / 'zrender/lib/dom/HandlerProxy.js'
    source = proxy.read_text(encoding='utf-8')
    check = 'isLocalEl(instance, event.target)'
    replacement = 'isLocalEl(instance, event.composedPath?.()[0] || event.target)'
    if source.count(check) == 1:
        proxy.write_text(source.replace(check, replacement), encoding='utf-8')
    elif replacement not in source:
        raise RuntimeError('Recheck zrender shadow DOM handling before updating ECharts')

    # The upstream UMD plugin must register with the bundle's own ECharts,
    # not a second copy of the library or a notebook's window.echarts.
    plugin = modules / 'echarts-gl/dist/echarts-gl.min.js'
    (dist / 'echarts-gl.js').write_text(
        'export default function install(echarts) {\n'
        'const module = {}, exports = {}, require = () => echarts;\n'
        + plugin.read_text(encoding='utf-8') + '\n}\n', encoding='utf-8',
    )
    shutil.copyfile(modules / 'zrender/LICENSE', dist / 'zrender.LICENSE.txt')
    shutil.copyfile(modules / 'echarts/NOTICE', dist / 'echarts.NOTICE.txt')
    shutil.copyfile(modules / 'echarts/licenses/LICENSE-d3', dist / 'd3.LICENSE.txt')
    shutil.copyfile(plugin.with_suffix('.js.LICENSE.txt'), dist / 'echarts-gl.min.js.LICENSE.txt')
