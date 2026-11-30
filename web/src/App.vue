<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import MediaIcon from './MediaIcon.vue'
import TraitChip from './TraitChip.vue'
import UnitHex from './UnitHex.vue'
import UnitStrip from './UnitStrip.vue'
import { postJson, request } from './api'
import type { Holder, Reference, Saved, State, Template, Variant } from './api'

const pages = [
  { id: 'comps', name: '阵容推荐', mark: '▤', summary: '查看常见阵容，按人口筛选，然后把阵容带入变阵分析。' },
  { id: 'emblems', name: '转职分析', mark: '✦', summary: '比较同一个转职由不同棋子携带时的表现。' },
  { id: 'variants', name: '固定阵容变阵', mark: '◇', summary: '锁定要保留的棋子，查找样本中实际出现过的变阵。' },
  { id: 'augments', name: '海克斯图鉴', mark: '◈', summary: '查看本赛季的强化效果、公开梯度和羁绊适配情况。' },
  { id: 'sources', name: '数据管理', mark: '↧', summary: '更新猫咪 TFT 快照，导入本地保存的 TFTable 页面。' },
] as const
type Page = typeof pages[number]['id']
const page = ref<Page>('comps')
const info = ref<State>()
const active = computed(() => pages.find(item => item.id === page.value)!)
const snapshot = computed(() => info.value?.maomi ?? null)
const catalog = computed(() => snapshot.value?.catalog)
const units = computed(() => Object.fromEntries((catalog.value?.units ?? []).map(u => [u.id, u])))
const traits = computed(() => Object.fromEntries((catalog.value?.traits ?? []).map(t => [t.id, t])))
const items = computed(() => Object.fromEntries((catalog.value?.items ?? []).map(item => [item.id, item])))
const unitName = (id: string) => units.value[id]?.name ?? id
const patch = ref('')
const level = ref(0)
const rank = ref(-1)
const minimum = ref(20)
const term = ref('')
const emblem = ref('')
const selectedEmblem = computed(() => catalog.value?.emblems.find(row => row.id === emblem.value))
const carrier = ref('')
const requiredTrait = ref('')
const traitLevel = ref(0)
const board = ref<string[]>([])
const locked = ref<string[]>([])
const boardName = ref('')
const holders = ref<Holder[] | null>(null)
const variantRows = ref<Variant[] | null>(null)
const references = ref<(Reference & {patch: string; environment: string})[]>([])
const busy = ref(false)
const refreshingMedia = ref(false)
const media = computed(() => info.value?.media ?? {total: 0, cached: 0})
const theme = ref<'light' | 'dark'>(window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
try {
  const preferred = localStorage.getItem('tft-planner-theme')
  if (preferred === 'light' || preferred === 'dark') theme.value = preferred
} catch {
  // 浏览器禁用存储时仍使用系统主题。
}
watch(theme, value => { document.documentElement.dataset.theme = value }, { immediate: true })

function toggleTheme() {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  try { localStorage.setItem('tft-planner-theme', theme.value) }
  catch { /* 当前会话仍可切换主题。 */ }
}
const error = ref('')
const notice = ref('')
const uploadPatch = ref('')
const uploadFile = ref<HTMLInputElement>()
const compSort = ref('avg_place')
let syncTimer: ReturnType<typeof setTimeout> | undefined

const percent = (n?: number | null) => typeof n === 'number' ? (n * 100).toFixed(1) + '%' : '—'
const decimal = (n?: number | null) => typeof n === 'number' ? n.toFixed(2) : '—'
const integer = (n?: number | null) => typeof n === 'number' ? n.toLocaleString('zh-CN') : '—'
const time = (value?: string | null) => value ? new Date(value).toLocaleString('zh-CN', {hour12: false}) : '—'
const matching = (value: string) => value.toLowerCase().includes(term.value.trim().toLowerCase())
const templates = computed(() => (catalog.value?.templates ?? []).filter(row => (!level.value || row.population === level.value) &&
  (matching(row.name) || row.units.some(id => matching(unitName(id))))).sort((a, b) =>
    compSort.value === 'samples' ? (b.samples ?? 0) - (a.samples ?? 0) :
    compSort.value === 'top4' ? (b.top4 ?? 0) - (a.top4 ?? 0) : (a.avg_place ?? 9) - (b.avg_place ?? 9)))
const augments = computed(() => (catalog.value?.augments ?? []).filter(a => matching(a.name) || matching(a.description))
  .map(a => ({...a, applicable: a.traits.filter(t => board.value.some(id => units.value[id]?.traits.includes(t)))}))
  .sort((a, b) => b.applicable.length - a.applicable.length).slice(0, 90))
const picking = computed(() => (catalog.value?.units ?? []).filter(u => matching(u.name)).sort((a, b) => (a.cost ?? 9) - (b.cost ?? 9)))
const external = computed(() => (info.value?.tftable ?? []).filter(e => e.comps.length > 0))
const externalEmblems = computed(() => (info.value?.tftable ?? []).filter(e => e.emblems.length > 0))
const rankOptions = computed(() => [{id: -1, name: '快照全部样本'}, ...(snapshot.value?.ranks ?? [])])
const breakpoints = computed(() => catalog.value?.traits.find(t => t.id === requiredTrait.value)?.breakpoints ?? [])

async function load() {
  info.value = await request<State>('/state' + (patch.value ? '?patch=' + encodeURIComponent(patch.value) : ''))
  if (info.value.sync.state === 'running') {
    clearTimeout(syncTimer)
    syncTimer = setTimeout(() => load().catch(e => error.value = e.message), 2000)
  }
}

function clearResults() {
  holders.value = null
  variantRows.value = null
  references.value = []
}

function show(id: Page, keepFilters = false) {
  page.value = id
  error.value = ''
  term.value = ''
  if (!keepFilters) {
    level.value = id === 'variants' ? 8 : 0
  }
}

async function action(fn: () => Promise<void>) {
  if (busy.value) return
  error.value = ''
  notice.value = ''
  busy.value = true
  try { await fn() }
  catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}

function switchPatch(event: Event) {
  patch.value = (event.target as HTMLSelectElement).value
  board.value = []
  locked.value = []
  boardName.value = ''
  emblem.value = ''
  carrier.value = ''
  requiredTrait.value = ''
  rank.value = -1
  clearResults()
  void action(load)
}

function selectBoard(row: Template | Saved) {
  board.value = [...row.units].slice(0, 12)
  locked.value = 'carry' in row && row.carry ? [row.carry] : []
  boardName.value = row.name
  carrier.value = ''
  clearResults()
  show('variants')
  if ('population' in row && row.population) level.value = row.population
}

function toggleUnit(id: string) {
  if (board.value.includes(id)) {
    board.value = board.value.filter(u => u !== id)
    locked.value = locked.value.filter(u => u !== id)
    if (carrier.value === id) carrier.value = ''
  } else if (board.value.length < 12) board.value = [...board.value, id]
  clearResults()
}

function toggleLock(id: string) {
  locked.value = locked.value.includes(id) ? locked.value.filter(u => u !== id) : [...locked.value, id].slice(0, 10)
}

function findHolders() {
  if (!snapshot.value || !emblem.value) return
  void action(async () => {
    const query = new URLSearchParams({ patch: snapshot.value!.patch, level: String(level.value),
      rank: String(rank.value), minimum: String(minimum.value) })
    locked.value.forEach(id => query.append('locked', id))
    const result = await request<{results: Holder[]; tftable: typeof references.value}>(
      '/emblems/' + encodeURIComponent(emblem.value) + '?' + query)
    holders.value = result.results
    references.value = result.tftable
  })
}

function findVariants() {
  if (!snapshot.value || !board.value.length) return
  if (emblem.value && !carrier.value) {
    error.value = '请选择转职携带者，或将转职设置为无。'
    return
  }
  void action(async () => {
    const result = await request<{results: Variant[]}>('/variants', postJson({
      patch: snapshot.value!.patch, units: board.value, locked: locked.value, level: level.value || 8,
      rank: rank.value, minimum: minimum.value, emblem: emblem.value || null, carrier: carrier.value || null,
      required_trait: requiredTrait.value, trait_level: traitLevel.value,
    }))
    variantRows.value = result.results
  })
}

function useExample(row: Holder) {
  board.value = row.example.filter(id => Boolean(units.value[id])).slice(0, 12)
  locked.value = board.value.includes(row.holder) ? [row.holder] : []
  carrier.value = locked.value[0] ?? ''
  boardName.value = unitName(row.holder) + '转职样本阵容'
  show('variants')
}

function save() {
  if (!snapshot.value || !board.value.length) return
  void action(async () => {
    await request('/saved', postJson({ patch: snapshot.value!.patch, name: boardName.value.trim() || '我的阵容', units: board.value }))
    await load()
    notice.value = '阵容已保存'
  })
}

function removeSave(id: number) {
  void action(async () => { await request('/saved/' + id, {method: 'DELETE'}); await load() })
}

function sync() {
  void action(async () => { await request('/sync/maomi', {method: 'POST'}); await load() })
}

function refreshMedia() {
  void action(async () => {
    refreshingMedia.value = true
    try {
      await request('/media/refresh', { method: 'POST' })
      await load()
      const { cached, total } = media.value
      notice.value = total === 0 ? '当前快照没有可用的图标路径。' : cached === total
        ? '当前补丁的图标已全部缓存。'
        : '已缓存 ' + cached + ' / ' + total + ' 张，可再次刷新剩余图标。'
    } finally {
      refreshingMedia.value = false
    }
  })
}

function importFile() {
  const file = uploadFile.value?.files?.[0]
  if (!file) { error.value = '请选择保存的 TFTable 网页。'; return }
  void action(async () => {
    const body = new FormData()
    body.append('file', file)
    body.append('patch', uploadPatch.value)
    await request('/import/tftable', { method: 'POST', body })
    await load()
    notice.value = 'TFTable 快照已导入'
    if (uploadFile.value) uploadFile.value.value = ''
  })
}

watch(requiredTrait, () => { traitLevel.value = breakpoints.value[0] ?? 0 })
watch([emblem, level, rank, minimum, locked, carrier, requiredTrait, traitLevel], clearResults)
onMounted(() => action(load))
onUnmounted(() => clearTimeout(syncTimer))
</script>

<template>
  <header class="navbar">
    <div class="navbar__inner">
      <a class="navbar__brand" href="#" @click.prevent="show('comps')" aria-label="云顶阵容研究室首页">
        <span class="brand-mark" aria-hidden="true">◇</span>
        <span class="brand-text">云顶阵容研究室</span>
      </a>
      <nav class="navbar__nav" aria-label="主导航">
        <button v-for="item in pages" :key="item.id" class="nav-pill"
          :aria-current="page === item.id ? 'page' : undefined"
          :class="{ current: page === item.id }" @click="show(item.id)">
          <span aria-hidden="true">{{ item.mark }}</span>{{ item.name }}
        </button>
      </nav>
      <div class="navbar__tools">
        <label v-if="info?.patches.length" class="patch-pill">补丁
          <select :value="snapshot?.patch" :disabled="busy" @change="switchPatch">
            <option v-for="item in info.patches" :value="item.patch" :key="item.patch">{{ item.patch }}</option>
          </select>
        </label>
        <button type="button" class="icon-button"
          :title="theme === 'dark' ? '切换浅色主题' : '切换深色主题'"
          :aria-label="theme === 'dark' ? '切换浅色主题' : '切换深色主题'" @click="toggleTheme">
          <span aria-hidden="true">{{ theme === 'dark' ? '☀' : '☾' }}</span>
        </button>
      </div>
    </div>
  </header>
  <main class="page">
    <header class="page-head">
      <div><h1>{{ active.name }}</h1><p>{{ active.summary }}</p></div>
      <div v-if="snapshot" class="source-mark"><span class="status-dot"></span><div><strong>猫咪 TFT · {{ snapshot.patch }}</strong><small>{{ integer(snapshot.samples) }} 条样本 · 区服未确认</small></div></div>
    </header>

    <p v-if="error" class="alert error" role="alert">{{ error }}</p>
    <p v-if="notice" class="alert" role="status">{{ notice }}</p>
    <p v-if="info?.sync.message && (page === 'sources' || !snapshot)" class="alert" :class="{error: info.sync.state === 'error'}" role="status">{{ info.sync.message }}</p>

    <section v-if="!info && !error" class="empty" aria-live="polite">正在读取本地数据…</section>
    <section v-else-if="!snapshot && page !== 'sources' && (page !== 'comps' || !external.length) && (page !== 'emblems' || !externalEmblems.length)" class="empty">
      <h2>导入第一份快照</h2>
      <p>从猫咪 TFT 导入对局后，即可查询阵容、转职和变阵。</p>
      <button class="button primary" :disabled="info?.sync.state === 'running' || busy" @click="sync">导入猫咪 TFT</button>
      <button class="button quiet" @click="show('sources')">查看数据入口</button>
    </section>

    <template v-if="page === 'comps' && (snapshot || external.length)">
      <div v-if="snapshot" class="toolbar">
        <label class="grow">搜索阵容或棋子<input v-model="term" placeholder="例如：阿狸" /></label>
        <label>人口<select v-model.number="level"><option :value="0">全部</option><option v-for="n in [7,8,9,10]" :key="n" :value="n">{{n}} 人口</option></select></label>
        <label>排序<select v-model="compSort"><option value="avg_place">平均名次</option><option value="top4">前四率</option><option value="samples">样本数</option></select></label>
      </div>
      <div v-if="templates.length" class="comp-grid">
        <article v-for="row in templates" :key="row.name" class="card comp-card">
          <div class="comp-card__top"><div><span class="fine">{{ row.population || '—' }} 人口 · 猫咪 TFT</span><h2 class="comp-card__name">{{ row.name }}</h2></div><div class="metric"><b>{{ decimal(row.avg_place) }}</b><small>平均名次</small></div></div>
          <UnitStrip :ids="row.units" :units="units" />
          <div v-if="row.carry && row.carry_items?.length" class="loadout">
            <span>{{ unitName(row.carry) }}常见装备</span>
            <MediaIcon v-for="id in row.carry_items" :key="id" :source="items[id]?.image"
              :alt="items[id]?.name ?? id" :title="items[id]?.name ?? id" :size="24" />
          </div>
          <div class="comp-card__foot"><span>{{ integer(row.samples) }} 样本 · 前四 {{ percent(row.top4) }}</span><button class="text-button" @click="selectBoard(row)">规划变阵 →</button></div>
        </article>
      </div>
      <div v-else-if="snapshot" class="empty">没有符合条件的阵容模板。</div>
      <section v-for="entry in external" :key="entry.route + entry.patch" class="card data-panel">
        <h2>TFTable · {{ entry.route === '/trends' ? '趋势' : '阵容' }}参考</h2>
        <p class="fine">{{entry.patch || '版本未标明'}} · {{entry.environment === 'pbe' ? '测试服' : entry.environment === 'live' ? '正式服' : '环境未确认'}} · 区服未确认</p>
        <div class="table-wrap"><table class="ds-table"><thead><tr><th>阵容</th><th>平均名次</th><th>名次变化</th><th>登顶份额</th><th>前四份额</th></tr></thead>
          <tbody><tr v-for="row in entry.comps.filter(c => matching(c.name))" :key="row.id"><td>{{row.name.replaceAll('_', ' ')}}</td><td>{{decimal(row.avg_place)}}</td><td>{{decimal(row.trend_delta)}}</td><td>{{percent(row.win_share)}}</td><td>{{percent(row.top4_share)}}</td></tr></tbody>
        </table></div>
      </section>
    </template>

    <template v-if="page === 'emblems'">
      <form v-if="snapshot" class="toolbar" @submit.prevent="findHolders">
        <label class="grow">转职<select v-model="emblem" required><option value="">选择转职</option><option v-for="v in catalog?.emblems" :key="v.id" :value="v.id">{{v.name}}</option></select></label>
        <label>人口<select v-model.number="level"><option :value="0">全部</option><option v-for="n in [7,8,9,10]" :key="n" :value="n">{{n}} 人口</option></select></label>
        <label>段位<select v-model.number="rank"><option v-for="r in rankOptions" :key="r.id" :value="r.id">{{r.name}}</option></select></label>
        <label>最低样本<input type="number" min="1" max="10000" v-model.number="minimum" required /></label>
        <button type="submit" class="button primary" :disabled="busy || !emblem">{{busy ? '正在查询…' : '查找携带者'}}</button>
      </form>
      <div v-if="selectedEmblem" class="selected-emblem">
        <MediaIcon :source="selectedEmblem.image" :alt="selectedEmblem.name" :size="26" />
        <span>{{ selectedEmblem.name }}</span>
        <TraitChip v-if="selectedEmblem.trait" :trait="traits[selectedEmblem.trait]" :name="selectedEmblem.trait" />
      </div>
      <p v-if="locked.length" class="fine">保留棋子：{{locked.map(unitName).join('、')}} <button class="text-button" @click="locked = []">清除</button></p>
      <div v-if="holders?.length" class="comp-grid">
        <article v-for="row in holders" :key="row.holder" class="card comp-card">
          <div class="comp-card__top"><div><span class="fine">猫咪 TFT · {{integer(row.samples)}} 样本</span><h2 class="comp-card__name">{{unitName(row.holder)}}</h2></div><div class="metric"><b>{{decimal(row.avg_place)}}</b><small>平均名次</small></div></div>
          <UnitStrip :ids="row.example" :units="units" />
          <p class="fine">常见终局示例</p>
          <div v-if="row.trait_changes.length" class="chips">
            <TraitChip v-for="change in row.trait_changes" :key="change.id" :trait="traits[change.id]"
              :name="change.name" :previous="change.before" :level="change.after" />
          </div>
          <div class="comp-card__foot"><span>前四 {{percent(row.top4)}} · 登顶 {{percent(row.win_rate)}}</span><button class="text-button" @click="useExample(row)">使用此棋盘 →</button></div>
        </article>
      </div>
      <div v-else-if="holders" class="empty">没有达到最低样本量的携带者。可以调整人口、段位或样本门槛。</div>
      <section v-for="entry in externalEmblems" :key="entry.patch" class="card data-panel">
        <h2>TFTable · 转职参考</h2>
        <p class="fine">{{entry.patch || '版本未标明'}} · {{entry.environment === 'pbe' ? '测试服' : '区服未确认'}}</p>
        <details v-for="row in (references.length ? entry.emblems.filter(e => references.some(r => r.id === e.id && r.patch === entry.patch)) : entry.emblems)" :key="row.id">
          <summary>{{row.name}} <small>{{row.units.length}} 名棋子 · {{row.comps.length}} 套阵容</small></summary>
          <p>{{row.comps.map(c => c.name.replaceAll('_', ' ')).join('、') || '暂无阵容'}}</p>
          <div class="unit-strip"><span v-for="unit in row.units" :key="unit.id" class="pick-item">{{unitName(unit.id)}} <small v-if="unit.necessity != null">· {{decimal(unit.necessity)}}</small></span></div>
        </details>
      </section>
    </template>

    <template v-if="page === 'variants' && snapshot">
      <div class="variant-layout">
        <section class="card data-panel">
          <h2>原阵容 <small>{{board.length}} / 12</small></h2>
          <p class="fine">点击棋子切换锁定状态。锁定棋子会出现在每个方案中。</p>
          <div class="board-slots">
            <div v-for="id in board" :key="id" class="board-unit" :class="{ pinned: locked.includes(id) }">
              <button class="board-lock" :aria-pressed="locked.includes(id)" @click="toggleLock(id)">
                <UnitHex :unit="units[id]" :fallback-name="id" size="sm" /><small>{{locked.includes(id) ? '已锁定' : '可替换'}}</small></button>
              <button class="remove-unit" :aria-label="'移除' + unitName(id)" @click="toggleUnit(id)">×</button>
            </div>
            <span v-for="n in Math.max(0, (level || 8) - board.length)" :key="'slot-' + n" class="board-slot" aria-hidden="true"></span>
          </div>
          <form class="save-row" @submit.prevent="save"><input v-model="boardName" aria-label="阵容名称" placeholder="给这套阵容命名" maxlength="80" /><button class="button quiet" type="submit" :disabled="!board.length || busy">保存阵容</button></form>
          <div v-if="info?.saved.length" class="saved"><span v-for="row in info.saved" :key="row.id"><button class="text-button" @click="selectBoard(row)">{{row.name}}</button><button class="remove-unit" :aria-label="'删除收藏' + row.name" @click="removeSave(row.id)">×</button></span></div>
        </section>
        <section class="card data-panel picker">
          <label>添加棋子<input v-model="term" placeholder="搜索棋子" /></label>
          <div class="pick-list"><button v-for="u in picking" :key="u.id" :class="{ selected: board.includes(u.id) }" class="pick-item" :aria-pressed="board.includes(u.id)" @click="toggleUnit(u.id)">
            <MediaIcon :source="u.image" :alt="u.name" :size="22" />{{u.name}}
          </button></div>
        </section>
      </div>
      <form class="toolbar" @submit.prevent="findVariants">
        <label>目标人口<select v-model.number="level"><option v-for="n in [6,7,8,9,10,11,12]" :key="n" :value="n">{{n}} 人口</option></select></label>
        <label>段位<select v-model.number="rank"><option v-for="r in rankOptions" :key="r.id" :value="r.id">{{r.name}}</option></select></label>
        <label>最低样本<input type="number" min="1" max="10000" v-model.number="minimum" required /></label>
        <label>转职推演<select v-model="emblem"><option value="">无</option><option v-for="v in catalog?.emblems" :key="v.id" :value="v.id">{{v.name}}</option></select></label>
        <label v-if="emblem">携带者<select v-model="carrier" required><option value="">选择棋子</option><option v-for="id in board" :key="id" :value="id">{{unitName(id)}}</option></select></label>
        <label>保留羁绊<select v-model="requiredTrait"><option value="">不限</option><option v-for="trait in catalog?.traits.filter(t => t.breakpoints.length)" :key="trait.id" :value="trait.id">{{trait.name}}</option></select></label>
        <label v-if="requiredTrait">最低羁绊档位<select v-model.number="traitLevel"><option v-for="n in breakpoints" :key="n" :value="n">{{n}}</option></select></label>
        <button type="submit" class="button primary" :disabled="busy || !board.length">{{busy ? '正在查询…' : '查找变阵'}}</button>
      </form>
      <p v-if="emblem" class="fine">只统计该棋子确实携带这个转职的终局。羁绊变化按棋子和所选转职计算。</p>
      <div v-if="variantRows?.length" class="comp-grid">
        <article v-for="row in variantRows" :key="row.units.join('|')" class="card comp-card">
          <div class="comp-card__top"><div><span class="fine">{{integer(row.samples)}} 样本 · 前四 {{percent(row.top4)}}</span><h2 class="comp-card__name">{{row.add.length + row.remove.length ? '换 ' + (row.add.length + row.remove.length) + ' 张牌' : '原阵容'}}</h2></div><div class="metric"><b>{{decimal(row.avg_place)}}</b><small>平均名次</small></div></div>
          <p class="swaps"><span>上 {{row.add.map(unitName).join('、') || '—'}}</span><span>下 {{row.remove.map(unitName).join('、') || '—'}}</span></p>
          <UnitStrip :ids="row.units" :units="units" :added="row.add" />
          <div v-if="row.trait_changes.length" class="chips">
            <TraitChip v-for="change in row.trait_changes" :key="change.id" :trait="traits[change.id]"
              :name="change.name" :previous="change.before" :level="change.after" />
          </div>
          <p v-else class="fine">推演羁绊档位无变化</p>
        </article>
      </div>
      <div v-else-if="variantRows" class="empty">没有找到符合条件的变阵。可以解锁一张棋子或降低样本门槛。</div>
    </template>

    <template v-if="page === 'augments' && snapshot">
      <div class="toolbar"><label class="grow">搜索强化<input v-model="term" placeholder="按名称或效果搜索" /></label></div>
      <p class="fine">{{board.length ? '按已选阵容的羁绊优先展示。' : '在固定阵容变阵页选好棋子后，可按阵容羁绊查看适配。'}}<span v-if="!catalog?.augments.some(a => a.ratings.length)"> 当前快照没有公开强化梯度。</span></p>
      <div class="augment-grid">
        <article v-for="row in augments" :key="row.id" class="augment-card">
          <MediaIcon :source="row.image" :alt="row.name" :size="44" />
          <div class="augment-card__body">
            <span class="rarity" :data-rarity="row.rarity">{{({silver:'银色',gold:'金色',prismatic:'彩色'} as Record<string, string>)[row.rarity] ?? row.rarity}}</span>
            <h2>{{row.name}}</h2>
            <p>{{row.description}}</p>
            <div v-if="row.applicable.length || row.ratings.length" class="augment-card__foot">
              <TraitChip v-for="id in row.applicable" :key="id" :trait="traits[id]" :name="id" />
              <span v-for="r in row.ratings" :key="r.stage" class="tier">{{r.stage}} {{r.tier}} 级</span>
            </div>
          </div>
        </article>
      </div>
      <div v-if="!augments.length" class="empty">没有找到符合条件的海克斯。</div>
    </template>

    <section v-if="page === 'sources'" class="comp-grid sources">
      <article class="card data-panel">
        <h2>猫咪 TFT</h2>
        <p>导入 S18 对局、装备、羁绊、推荐阵容和强化资料。</p>
        <dl v-if="snapshot" class="stat-list"><dt>统计版本</dt><dd>{{snapshot.patch}}</dd><dt>数据时间</dt><dd>{{time(snapshot.generated_at)}}</dd><dt>对局</dt><dd>{{integer(snapshot.matches)}}</dd><dt>玩家样本</dt><dd>{{integer(snapshot.samples)}}</dd><dt>区服</dt><dd>未确认</dd></dl>
        <div v-if="snapshot" class="media-row">
          <span v-if="media.total">图标已缓存 {{ media.cached }} / {{ media.total }}</span>
          <span v-else>图标尚未建立索引</span>
          <progress v-if="media.total" class="media-bar" :value="media.cached" :max="media.total"
            aria-label="当前补丁图标缓存进度"></progress>
        </div>
        <div class="card__actions">
          <button class="button primary" :disabled="busy || info?.sync.state === 'running'" @click="sync">{{info?.sync.state === 'running' ? '正在导入…' : '导入猫咪 TFT'}}</button>
          <button v-if="snapshot" class="button quiet" :disabled="busy" @click="refreshMedia">
            {{ refreshingMedia ? '正在补图…' : '刷新图标' }}
          </button>
          <a class="text-button" href="https://maomitft.com/index.html#explorer" target="_blank" rel="noopener">查看来源 ↗</a>
        </div>
      </article>
      <form class="card data-panel" @submit.prevent="importFile">
        <h2>TFTable</h2>
        <p>导入保存的阵容、趋势或装备页面 HTML。</p>
        <label>网页文件<input ref="uploadFile" type="file" accept=".html,.htm,text/html" required /></label>
        <label>版本（选填）<input v-model="uploadPatch" placeholder="例如 18.7 或 19.pbe.1126" maxlength="32" /></label>
        <div class="card__actions">
          <button type="submit" class="button primary" :disabled="busy">导入网页</button>
          <a class="text-button" href="https://tftable.cc/trends" target="_blank" rel="noopener">查看来源 ↗</a>
        </div>
      </form>
    </section>
  </main>
</template>
