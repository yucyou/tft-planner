export type Unit = { id: string; name: string; cost: number | null; traits: string[]; image?: string | null; ability?: string }
export type Trait = { id: string; name: string; breakpoints: number[]; image?: string | null }
export type Item = { id: string; name: string; image?: string | null }
export type Emblem = Item & { trait: string | null }
export type Augment = {
  id: string; name: string; rarity: string; description: string; traits: string[]
  ratings: { tier: string; stage?: string }[]; image?: string | null
}
export type Media = { total: number; cached: number }
export type Stats = { samples?: number; avg_place?: number; top4?: number; win_rate?: number }
export type Template = Stats & { name: string; units: string[]; carry: string | null; carry_items?: string[]; population: number | null }
export type Snapshot = {
  patch: string; samples: number; matches: number; region: string
  generated_at: string | null; imported_at: string; media?: Media
}
export type Reference = { id: string; name: string; units: {id: string; cost: number; necessity?: number; avg_place?: number}[]; comps: {id: string; name: string}[] }
export type Trend = { id: string; name: string; avg_place?: number; win_share?: number; top4_share?: number; trend_delta?: number }
export type External = { route: string; patch: string; environment: string; comps: Trend[]; emblems: Reference[] }
export type Catalog = { units: Unit[]; traits: Trait[]; emblems: Emblem[]; items?: Item[]; augments: Augment[]; templates: Template[] }
export type Saved = { id: number; name: string; units: string[] }
export type TraitChange = { id: string; name: string; before: number; after: number }
export type Holder = Stats & { holder: string; example: string[]; trait_changes: TraitChange[] }
export type Variant = Stats & { units: string[]; add: string[]; remove: string[]; trait_changes: TraitChange[] }
export type State = {
  maomi: (Snapshot & { catalog: Catalog; ranks: {id: number; name: string}[] }) | null
  patches: Snapshot[]; tftable: External[]; saved: Saved[]
  media: Media
  sync: { state: string; message: string; finished_at: string | null }
}

// 图标先取本地缓存，缺失时回退到猫咪 TFT 源站（与对局数据同源）。
export const mediaUrl = (relative?: string | null) => relative ? '/media/' + relative : ''
export const remoteMediaUrl = (relative?: string | null) => relative ? 'https://maomitft.com/assets/generated/' + relative : ''

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api' + path, options)
  if (!response.ok) {
    const result = await response.json().catch(() => ({}))
    throw new Error(typeof result.detail === 'string' ? result.detail : '请求失败（' + response.status + '）')
  }
  return response.status === 204 ? undefined as T : await response.json() as T
}

export function postJson(body: unknown): RequestInit {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}
