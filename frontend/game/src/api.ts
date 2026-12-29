export type Difficulty = "easy" | "medium" | "hard";
export type StatKey = "power" | "speed" | "iq" | "popularity";
export interface ArenaEffect { card_type?: StatKey | null; stat: StatKey; delta: number; label?: string; }

export interface CardData {
  card_id: string;
  name: string;
  display_name?: string;
  rare_instance?: {serial:number;serials:number[];owner_name:string;supply:number|null;issued:number|null;first_edition:boolean;featured:boolean;proof_code:string}|null;
  origin?: "official" | "custom";
  rarity: "normal" | "rare" | "epic" | "legend" | string;
  power: number;
  speed: number;
  iq: number;
  popularity: number;
  card_type: string;
  abilities: string[];
  biography: string;
  image_url: string;
  is_in_cooldown?: boolean;
  score?: number;
  upgrade?: UpgradePreview;
  inventory?: Record<string, number>;
}

export interface UpgradePreview {
  ok: boolean;
  error?: string;
  error_code?: string;
  upgrade_key?: string;
  card_id?: string;
  card_name?: string;
  from_rarity?: string;
  to_rarity?: string;
  price?: number;
  xp?: number;
  coins?: number;
  can_afford?: boolean;
  blocked_by_match?: boolean;
}

export interface UpgradeResult {
  ok: boolean;
  message: string;
  profile: ProfileData;
  data: { upgrade: UpgradePreview & { xp_gained: number; old_level: number; new_level: number }; card: CardData };
}

export interface DeckData {
  invalid_reason?: string;
  deck_id: string;
  deck_name: string;
  is_valid: boolean;
  total_points: number;
  synergy: { score: number; reasons: string[] };
  cards: CardData[];
}

export interface ClaimStatus { can_claim: boolean; remaining_seconds: number; pool_count: number; pool_exhausted?: boolean; }
export interface MissionData {
  mission_id: string; card_id: string; card_name: string; name: string; description: string;
  target: number; current_progress: number; progress_percent: number; completed: boolean;
  reward_claimed: boolean; rarity: string; can_claim: boolean;
  xp_reward?: number; coin_reward?: number; reward_text?: string; expires_at?: string; goals?: {current:number;target:number;event:string;label?:string}[];
}
export interface SkinData {
  skin_id: string; card_id: string; name: string; skin_type: string; image_url: string;
  price: number; description?: string; unlocked: number | boolean;
}
export interface SkinCollection { ok: boolean; active_skin_id: string | null; skins: SkinData[]; }
export interface AvatarFace {
  free_face_id?: string | null;
  uses_default?: boolean;
  card_id: string | null; rarity: string | null; name: string; image_url: string;
  kind: 'portrait' | 'legacy'; scale: number; offset_x: number; offset_y: number;
}
export interface AvatarItem {
  access_mode?:'free'|'shop'|'reward'|'both';
  item_id: string; kind: 'frame' | 'background'; title: string; price: number;
  free: boolean; enabled: boolean; for_sale: boolean; owned: boolean; ready: boolean;
  image_url: string; mask?: {image_url: string}; color?: string;
}
export interface AvatarAppearance {
  slot: 'profile' | 'easy' | 'deck'; inherit_profile: boolean;
  face: AvatarFace; frame: AvatarItem; background: AvatarItem;
}
export interface ArenaBackground extends AvatarItem {
  kind: 'background';
  games: number;
  wins: number;
  description: string;
  rules: Record<string, string[]>;
  full_url: string;
  fullImage?: string;
}
export interface MedalData { id:string; title:string; emoji:string; image_url?:string|null; }
export interface AchievementData extends MedalData { description:string; owned:boolean; completed:boolean; can_claim:boolean; reward_text:string; goals:{current:number;target:number;label:string}[]; }
export interface AchievementBoard { achievements:AchievementData[]; selected:MedalData|null; message?:string; }
export interface AvatarCatalog {
  items: AvatarItem[]; faces: AvatarFace[];
  face_offers?: (AvatarFace & {item_id:string;price:number})[];
  selections: Record<AvatarAppearance['slot'], AvatarAppearance>;
}
export interface FusionPreview {
  ok: boolean; target_rarity: "epic" | "legend"; source_rarity: "normal" | "epic";
  retained_card_id: string; consumed_card_ids: string[]; cards: CardData[]; xp: number;
}

export interface ProfileData {
  selected_medal?: MedalData | null;
  profile_card?: {card_id:string; name:string; rarity:"normal"|"epic"|"legend"} | null;
  rare_showcase?: {card_id:string;name:string;serial:number;first_edition:boolean;proof_code:string}|null;
  rare_collection?: Array<{card_id:string;name:string;serial:number;first_edition:boolean;proof_code:string}>;
  avatar?: { image_url: string };
  progression_v2_enabled?: boolean;
  economy?: { items: Record<string, number>; capacity: { slots: number; max_hearts: number }; shop: Record<string, { enabled: boolean }>; daily_ticket_percent: number; silver_claim_tickets: number };
  user_id?: number;
  first_name: string;
  username?: string;
  level: number;
  current_tier: string;
  hearts: number;
  max_hearts: number;
  heart_reset_seconds?: number;
  coins: number;
  total_score: number;
  current_xp?: number;
  xp_to_next_level?: number;
  tier_points?: number;
  stats?: Record<string, number>;
  best_card?: CardData | null;
  claim?: {
    can_claim: boolean;
    remaining_seconds: number;
    pool_exhausted?: boolean;
    message?: string | null;
  };
  counts?: {
    cards: number;
    decks: number;
    missions_ready: number;
    rarities: Record<string, number>;
  };
}

export interface CardPage {
  total: number;
  page: number;
  limit: number;
  page_count: number;
  cards: CardData[];
}

export interface CardFilters {
  page?: number;
  limit?: number;
  rarity?: string;
  sort?: string;
  query?: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly code?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface ThreeRoundAbilityState {
  abilities?: QuickAbility[];
  abilities_enabled?: boolean;
  my_ability_used?: boolean;
  my_ability?: { ability_key: string; round: number; title: string } | null;
  my_stat_locked?: boolean;
}

export interface ThreeRoundArena {
  arena_id: string; name_fa: string; emoji: string;
  boost_stat?: StatKey; boost_amount?: number; requires_card_type_match?: boolean;
  effects?: ArenaEffect[];
  abilities_enabled?: boolean; passives_enabled?: boolean;
  version?: number | null; background_url?: string | null;
}

export interface FightData extends ThreeRoundAbilityState {
  fight_id: string;
  player_card: CardData;
  ai_card: CardData | null;
  ai_name: string;
  aso_dialog: string;
  arena: ThreeRoundArena;
  current_round: number;
  available_stats: StatKey[];
  my_values?: Record<StatKey, number>;
  my_boosts?: Record<StatKey, number>;
}

export interface RoundData {
  fight?: FightData;
  round_number: number;
  player_stat: StatKey;
  player_value: number;
  player_boost: number;
  player_total: number;
  ai_stat: StatKey;
  ai_value: number;
  ai_boost: number;
  ai_total: number;
  round_winner: "player" | "ai" | "tie";
  player_rounds_won: number;
  ai_rounds_won: number;
  game_over: boolean;
  next_round: number;
  available_stats: StatKey[];
  aso_dialog: string;
  final_result?: {
    winner: "player" | "ai" | "tie";
    aso_dialog: string;
    rewards: Record<string, number>;
  };
}

export type QuickPhase = "card_selection" | "ability_selection" | "stat_selection" | "completed";

export interface QuickAbility {
  ability_key: string;
  quantity: number;
  title: string;
  description: string;
}

export interface QuickReport {
  moderation_closed?: boolean;
  message?: string;
  winner_id: number | null;
  is_tie: boolean;
  forfeit?: boolean;
  reason?: string;
  rewards?: Record<string, { xp: number; score: number; hearts_lost?: number }>;
  breakdown: Record<string, {
    card_name: string;
    selected_stat: StatKey;
    scored_stats?: StatKey[];
    base_components?: number[];
    final_components?: number[];
    base_value?: number;
    final_value: number;
  }>;
}

export interface QuickState {
  request_id: string;
  user_id: number;
  status: "waiting" | "accepted" | "active" | "completed" | "expired" | "cancelled";
  source: "random_queue" | "invite_link";
  variant: "normal" | "random" | "friendly" | "friendly_random";
  expires_at: string;
  matchmaking_status?: "waiting" | "matched";
  invite_token?: string;
  invite_url?: string;
  message?: string;
  opponent_id?: number;
  phase?: QuickPhase;
  scoring_rule?: string;
  deadline?: string;
  arena?: {
    id: string;
    arena_id?: string;
    version?: number | null;
    background_url?: string | null;
    name: string;
    emoji: string;
    effects: ArenaEffect[];
    abilities_enabled: boolean;
  };
  my_card?: CardData;
  my_final_values?: Partial<Record<StatKey, number>>;
  my_arena_effects?: ArenaEffect[];
  my_card_locked?: boolean;
  opponent_card_selected?: boolean;
  opponent_card?: CardData;
  abilities?: QuickAbility[];
  my_ability?: string;
  my_ability_locked?: boolean;
  opponent_ability_selected?: boolean;
  allowed_stats?: StatKey[];
  my_stat?: StatKey;
  my_stat_locked?: boolean;
  opponent_stat_selected?: boolean;
  report?: QuickReport;
}

export interface ThreeRoundState extends ThreeRoundAbilityState {
  request_id: string;
  user_id: number;
  status: QuickState["status"];
  source: QuickState["source"];
  expires_at: string;
  matchmaking_status?: "waiting" | "matched";
  invite_token?: string;
  invite_url?: string;
  opponent_id?: number;
  phase?: "card_selection" | "stat_selection" | "completed";
  round?: number;
  deadline?: string | null;
  arena?: ThreeRoundArena;
  my_card?: CardData | null;
  opponent_card?: CardData | null;
  my_card_locked?: boolean;
  opponent_card_selected?: boolean;
  my_stat_locked?: boolean;
  opponent_stat_selected?: boolean;
  my_values?: Record<StatKey, number>;
  my_boosts?: Record<StatKey, number>;
  available_stats?: StatKey[];
  rounds_won?: Record<string, number>;
  opponent_ability_used?: boolean;
  last_round?: ThreeRoundResult | null;
  report?: { moderation_closed?:boolean; message?:string; winner_id: number | null; is_tie: boolean; forfeit: boolean; reason?: string; rounds_won: Record<string, number>; rounds: ThreeRoundResult[]; rewards?: Record<string, { xp: number; score: number; hearts_lost?: number }> } | null;
}

export interface ThreeRoundResult {
  round: number;
  winner_id: number | null;
  values: Record<string, { stat: StatKey; base: number; boost: number; total: number }>;
  arena?: ThreeRoundState["arena"];
}

const API_BASE = "/api/v1";
const demoParams = new URLSearchParams(location.search);
const demoMode = demoParams.has("demo");
const denseDemoMode = demoParams.has("dense");
let demoRound = 0;
let demoQuickPolls = 0;
let demoQuick: QuickState | undefined;
let demoDecks: DeckData[] = [];
let demoClaimed = false;
let demoActiveSkin: string | null = null;

const demoBaseCards: CardData[] = [
  { card_id: "demo-heisenberg", name: "Heisenberg", rarity: "legend", power: 91, speed: 63, iq: 97, popularity: 86, card_type: "IQ_TYPE", abilities: ["ذهن برتر"], biography: "سلطان محاسبه و غافلگیری", image_url: "/card-images/heisenberg.png" },
  { card_id: "demo-batman", name: "Batman", rarity: "epic", power: 84, speed: 82, iq: 94, popularity: 96, card_type: "IQ_TYPE", abilities: ["آمادگی کامل"], biography: "شوالیه‌ای که همیشه نقشه دارد", image_url: "/card-images/batman.png" },
  { card_id: "demo-thanos", name: "Thanos", rarity: "legend", power: 99, speed: 58, iq: 88, popularity: 93, card_type: "POWER_TYPE", abilities: ["تعادل نهایی"], biography: "قدرتی که میدان را می‌لرزاند", image_url: "/card-images/thanos.png" },
];

const demoCards: CardData[] = denseDemoMode
  ? [
      ...demoBaseCards,
      ...Array.from({ length: 5 }, (_, index) => ({
        ...demoBaseCards[index % demoBaseCards.length],
        card_id: `demo-reserve-${index + 1}`,
        name: `${demoBaseCards[index % demoBaseCards.length].name} ${index + 2}`,
      })),
      ...Array.from({ length: 3 }, (_, index) => ({ ...demoBaseCards[index], card_id: `demo-normal-${index + 1}`, name: `Starter ${index + 1}`, rarity: "normal" })),
    ]
  : demoBaseCards;

function makeDemoQuick(source: QuickState["source"]): QuickState {
  demoQuickPolls = 0;
  demoQuick = {
    request_id: "demo-quick",
    user_id: 1,
    status: "waiting",
    source,
    variant: "normal",
    expires_at: new Date(Date.now() + 5 * 60_000).toISOString(),
    matchmaking_status: "waiting",
    invite_token: source === "invite_link" ? "TELBATTLE-DEMO" : undefined,
    invite_url: source === "invite_link" ? `${location.origin}/?demo=1&invite=TELBATTLE-DEMO` : undefined,
  };
  return { ...demoQuick };
}

function advanceDemoQueue(): QuickState {
  if (!demoQuick) return makeDemoQuick("random_queue");
  demoQuickPolls += 1;
  if (demoQuick.status === "waiting" && demoQuickPolls >= 1) {
    demoQuick = { ...demoQuick, status: "accepted", matchmaking_status: "matched", opponent_id: 202, phase: "card_selection", deadline: new Date(Date.now() + 60_000).toISOString() };
  }
  return { ...demoQuick };
}

function authHeaders(): Record<string, string> {
  const tg = window.Telegram?.WebApp;
  return tg?.initData
    ? { Authorization: `tma ${tg.initData}` }
    : { "X-Debug-User-Id": "1" };
}

let restrictedMessage = '';
async function requestJson<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (restrictedMessage) throw new ApiError(restrictedMessage, 403, 'account_restricted');
  const response = await fetch(API_BASE + path, {
    method,
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const payload = data as { error?: string; error_code?: string };
    if (payload.error_code === 'account_restricted') {
      restrictedMessage = payload.error || 'این حساب موقتاً قابل بازی نیست.';
      window.dispatchEvent(new CustomEvent('account-restricted', {detail:restrictedMessage}));
    }
    throw new ApiError(payload.error || "ارتباط با سرور برقرار نشد", response.status, payload.error_code);
  }
  return data as T;
}

async function request<T>(method: string, path: string, body?: unknown, imagesChanged?: () => void): Promise<T> {
  const data = await requestJson<T>(method, path, body);
  // Avatar catalogs can render before their authenticated image downloads finish.
  const images = resolvePrivateImages(data, imagesChanged);
  if (imagesChanged) void images.catch(() => imagesChanged());
  else await images;
  return data;
}

const avatarImages = new Map<string, Promise<string>>();
window.addEventListener('beforeunload', () => { for (const image of avatarImages.values()) void image.then(URL.revokeObjectURL); });

async function resolvePrivateImages(value: unknown, imagesChanged?: () => void): Promise<void> {
  if (!value || typeof value !== "object") return;
  const item = value as Record<string, unknown>;
  const children = Object.values(item).filter(part=>part && typeof part === "object")
    .map(part=>resolvePrivateImages(part, imagesChanged));
  if (typeof item.image_url === 'string' && item.image_url.startsWith('/api/v1/avatar/')) {
    const src = item.image_url;
    item.image_url = '';
    const key = JSON.stringify(authHeaders()) + src;
    const dynamic = src.includes('/render?');
    const load = async () => {
      const response = await fetch(src, {headers: authHeaders(), cache: 'no-store'});
      if (!response.ok) return '';
      return URL.createObjectURL(await response.blob());
    };
    if (!dynamic && !avatarImages.has(key)) avatarImages.set(key, load().catch(() => ''));
    try { item.image_url = await (dynamic ? load() : avatarImages.get(key)!); } catch { item.image_url = ''; }
    if (!item.image_url) avatarImages.delete(key);
    if (dynamic && item.image_url) window.setTimeout(() => URL.revokeObjectURL(String(item.image_url)), 120_000);
    imagesChanged?.();
  }
  if (typeof item.image_url === "string" && item.image_url.startsWith("/api/v1/custom/cards/")) {
    const src = item.image_url;
    item.image_url = "";
    try { const response = await fetch(src, { headers: authHeaders(), cache:"no-store" }); if (!response.ok) throw Error(); const url = URL.createObjectURL(await response.blob()); item.image_url=url; window.setTimeout(()=>URL.revokeObjectURL(url),60_000); } catch { item.image_url=""; }
  }
  await Promise.all(children);
}

async function requestCardAction<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const slot = `card-action:${path}:${JSON.stringify(body)}`;
  let key: string;
  try {
    key = sessionStorage.getItem(slot) || crypto.randomUUID();
    sessionStorage.setItem(slot, key);
  } catch {
    key = crypto.randomUUID();
  }
  try {
    const result = await request<T>("POST", path, { ...body, request_key: key });
    try { sessionStorage.removeItem(slot); } catch { /* Storage may be disabled. */ }
    return result;
  } catch (error) {
    // A transport failure may have happened after the server committed.
    if (error instanceof ApiError && error.status < 500) {
      try { sessionStorage.removeItem(slot); } catch { /* Storage may be disabled. */ }
    }
    throw error;
  }
}

export interface AbilityShopProduct {
  key: string;
  title: string;
  description: string;
  quantity: number;
  price: number;
  enabled: boolean;
}

export interface ShopCatalog {
  revision: number;
  items: Array<{key:string;title:string;description:string;order:number;price:number;enabled:boolean}>;
  coins: {title:string;text:string;custom_text:string;enabled:boolean;order:number;packages:Array<{id:string;title:string;description:string;coins:number;price_toman:number;order:number}>};
  custom: {title:string;text:string;enabled:boolean;order:number;has_image:boolean};
}

export const api = {
  async activity(): Promise<void> { await request('POST','/activity'); },
  async shopCatalog(): Promise<ShopCatalog> {return request('GET','/shop/catalog');},
  async profileCard(cardId:string, rarity:string, remove:boolean):Promise<{profile:ProfileData}> {
    return request("POST", "/profile/card", {card_id:cardId, rarity, remove});
  },
  async rareSelection(cardId:string,serial:number,showcase=false):Promise<{card:CardData;profile:ProfileData}> {
    return request('POST','/rare/selection',{card_id:cardId,serial,showcase});
  },
  async rareShowcaseClear(code?:string):Promise<{profile:ProfileData}> {return request('POST','/rare/showcase/clear',code?{proof_code:code}:{});},
  async rareVerify(code:string):Promise<{name:string;serial:number;owner_name:string;supply:number|null;issued:number|null;first_edition:boolean}> {
    return request('GET','/rare/verify/'+encodeURIComponent(code));
  },
  async achievements(imagesChanged?: () => void):Promise<AchievementBoard> {return request('GET','/achievements',undefined,imagesChanged);},
  async claimAchievement(id:string):Promise<AchievementBoard> {return request('POST','/achievements/'+encodeURIComponent(id)+'/claim');},
  async selectMedal(id:string|null):Promise<AchievementBoard> {return request('PUT','/achievements/selection',{id});},
  async avatars(imagesChanged?: () => void): Promise<AvatarCatalog> { return request('GET', '/avatar', undefined, imagesChanged); },
  async arenaGallery(imagesChanged: () => void): Promise<{arenas: ArenaBackground[]}> {
    return request('GET', '/avatar/arenas', undefined, imagesChanged);
  },
  async arenaImage(url: string): Promise<string> {
    const image = {image_url:url};
    await resolvePrivateImages(image);
    return image.image_url;
  },
  async saveAvatar(value: AvatarAppearance): Promise<AvatarCatalog> {
    return request('PUT', '/avatar', {slot:value.slot,inherit_profile:value.inherit_profile,
      card_id:value.face.card_id,rarity:value.face.rarity,free_face_id:value.face.uses_default ? null : value.face.free_face_id || null,frame_id:value.frame.item_id,
      background_id:value.background.item_id});
  },
  async customSettings(): Promise<{ quick_friendly_enabled: boolean; order_contact?: string | null }> { return request("GET","/custom/settings"); },
  async economyQuote(item: string): Promise<{ quote_id: string; price: number; config_version: number }> {
    return request('POST', '/economy/quote', { item });
  },
  async abilityShop(): Promise<{ products: AbilityShopProduct[] }> {
    return request('GET', '/economy/abilities');
  },
  async economyPurchase(quoteId: string): Promise<{ profile: ProfileData; abilities?: AbilityShopProduct[] }> {
    return request('POST', '/economy/purchase', { quote_id: quoteId });
  },
  async silverClaim(requestKey: string): Promise<{ card_id: string; rarity: string; card: CardData | null; profile: ProfileData }> {
    return request('POST', '/economy/claim/silver', { request_key: requestKey });
  },
  async copyPreview(cardId: string, target: string): Promise<{ ok: boolean; error?: string; required: number; upgrade_cards_required: number; xp: number; config_version: number }> {
    return request('GET', `/cards/${encodeURIComponent(cardId)}/fuse-copies/preview?target=${target}`);
  },
  async v2Upgrade(cardId: string, target: string, requestKey: string, configVersion: number): Promise<{ card?: CardData; xp_gained: number; profile: ProfileData }> {
    return request('POST', `/economy/cards/${encodeURIComponent(cardId)}/upgrade`, { target, request_key: requestKey, config_version: configVersion });
  },
  async sellPreview(cardId: string, rarity: string): Promise<{ price: number; config_version: number }> {
    return request('POST', `/economy/cards/${encodeURIComponent(cardId)}/sell/preview`, { rarity });
  },
  async sellCard(cardId: string, rarity: string, requestKey: string, configVersion: number): Promise<{ coins: number; profile: ProfileData }> {
    return request('POST', `/economy/cards/${encodeURIComponent(cardId)}/sell`, { rarity, request_key: requestKey, config_version: configVersion });
  },
  async profile(imagesChanged?: () => void): Promise<ProfileData> {
    if (demoMode) return {
      first_name: "فرمانده",
      level: 12,
      current_tier: "Gold",
      hearts: 4,
      max_hearts: 5,
      coins: 1840,
      total_score: 7620,
      counts: { cards: demoCards.length, decks: demoDecks.length, missions_ready: 1, rarities: {} },
    };
    const profile = await requestJson<ProfileData>("GET", "/profile");
    // The lobby shows initials. Leave its private portrait unfetched until a HUD needs it.
    const { avatar, ...details } = profile;
    void resolvePrivateImages(details).then(() => imagesChanged?.()).catch(() => undefined);
    return profile;
  },
  async loadProfileAvatar(avatar: NonNullable<ProfileData["avatar"]>): Promise<void> {
    await resolvePrivateImages(avatar);
  },
  async cardPage(filters: CardFilters = {}): Promise<CardPage> {
    if (demoMode) {
      const rarity = filters.rarity || "all";
      const query = (filters.query || "").trim().toLocaleLowerCase();
      const page = filters.page || 1;
      const limit = filters.limit || 20;
      let cards = demoCards.filter((card) => rarity === "all" || card.rarity === rarity);
      if (query) cards = cards.filter((card) => card.name.toLocaleLowerCase().includes(query));
      const total = cards.length;
      return {
        total,
        page,
        limit,
        page_count: Math.max(1, Math.ceil(total / limit)),
        cards: cards.slice((page - 1) * limit, page * limit),
      };
    }
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value !== undefined && value !== "") params.set(key, String(value));
    });
    return request("GET", `/cards?${params.toString()}`);
  },
  async cardDetail(cardId: string): Promise<CardData> {
    if (demoMode) {
      const card = demoCards.find((item) => item.card_id === cardId) || demoCards[0];
      const target = card.rarity === "normal" ? "epic" : card.rarity === "epic" ? "legend" : undefined;
      return { ...card, upgrade: target ? { ok: true, upgrade_key: `${card.rarity}_to_${target}`, card_id: card.card_id, card_name: card.name, from_rarity: card.rarity, to_rarity: target, price: target === "epic" ? 100 : 500, xp: target === "epic" ? 15 : 30, coins: 1840, can_afford: true, blocked_by_match: false } : { ok: false, error: "این کارت قابلیت ارتقای بیشتر ندارد", error_code: "not_upgradeable" } };
    }
    return request("GET", `/cards/${encodeURIComponent(cardId)}`);
  },
  async upgradePreview(cardId: string): Promise<UpgradePreview> {
    if (demoMode) return (await this.cardDetail(cardId)).upgrade || { ok: false, error: "قابل ارتقا نیست" };
    return request("POST", `/cards/${encodeURIComponent(cardId)}/upgrade/preview`);
  },
  async upgradeCard(cardId: string, upgradeKey: string): Promise<UpgradeResult> {
    if (demoMode) {
      const index = demoCards.findIndex((card) => card.card_id === cardId);
      const source = index >= 0 ? demoCards[index] : demoCards[0];
      const target = source.rarity === "normal" ? "epic" : "legend";
      const upgraded = { ...source, rarity: target };
      if (index >= 0) demoCards[index] = upgraded;
      return { ok: true, message: "کارت با موفقیت ارتقا پیدا کرد", profile: await this.profile(), data: { upgrade: { ok: true, upgrade_key: upgradeKey, to_rarity: target, xp_gained: target === "epic" ? 15 : 30, old_level: 12, new_level: 12 }, card: upgraded } };
    }
    return requestCardAction(`/cards/${encodeURIComponent(cardId)}/upgrade`, { upgrade_key: upgradeKey });
  },
  async activateCardForm(cardId: string, rarity: string): Promise<CardData> {
    if (demoMode) return { ...(await this.cardDetail(cardId)), rarity };
    return (await request<{ card: CardData }>("POST", `/cards/${encodeURIComponent(cardId)}/active-form`, { rarity })).card;
  },
  async fuseCopies(cardId: string, target: "epic" | "legend"): Promise<{ card: CardData; xp_gained: number; profile: ProfileData }> {
    if (demoMode) return { card: { ...(await this.cardDetail(cardId)), rarity: target }, xp_gained: target === "epic" ? 15 : 30, profile: await this.profile() };
    return requestCardAction(`/cards/${encodeURIComponent(cardId)}/fuse-copies`, { target });
  },
  async cards(matchKey?: string): Promise<CardData[]> {
    if (demoMode) return demoCards;
    const first = await request<CardPage>("GET", `/cards?limit=60&page=1${matchKey ? `&match_key=${encodeURIComponent(matchKey)}` : ""}`);
    const cards = [...first.cards];
    for (let page = 2; page <= first.page_count; page += 1) {
      const next = await request<CardPage>("GET", `/cards?limit=60&page=${page}${matchKey ? `&match_key=${encodeURIComponent(matchKey)}` : ""}`);
      cards.push(...next.cards);
    }
    return cards;
  },
  async decks(): Promise<DeckData[]> {
    if (demoMode) return demoDecks.map((deck) => ({ ...deck, cards: [...deck.cards] }));
    return (await request<{ decks: DeckData[] }>("GET", "/decks")).decks;
  },
  async createDeck(name: string, cardIds: string[]): Promise<DeckData> {
    if (demoMode) {
      const cards = cardIds.map((id) => demoCards.find((card) => card.card_id === id)).filter(Boolean) as CardData[];
      const deck: DeckData = { deck_id: `demo-deck-${Date.now()}`, deck_name: name || `دک ${demoDecks.length + 1}`, is_valid: cards.length === 4, total_points: cards.reduce((sum, card) => sum + (card.rarity === "legend" ? 3 : card.rarity === "normal" ? 1 : 2), 0), synergy: { score: 0, reasons: [] }, cards };
      demoDecks = [...demoDecks, deck];
      return deck;
    }
    return (await request<{ data: DeckData }>("POST", "/decks", { name, card_ids: cardIds })).data;
  },
  async updateDeck(deckId: string, name: string, cardIds: string[]): Promise<DeckData> {
    if (demoMode) {
      const cards = cardIds.map((id) => demoCards.find((card) => card.card_id === id)).filter(Boolean) as CardData[];
      const current = demoDecks.find((deck) => deck.deck_id === deckId)!;
      const updated = { ...current, deck_name: name, cards };
      demoDecks = demoDecks.map((deck) => deck.deck_id === deckId ? updated : deck);
      return updated;
    }
    return (await request<{ data: DeckData }>("PUT", `/decks/${encodeURIComponent(deckId)}`, { name, card_ids: cardIds })).data;
  },
  async deleteDeck(deckId: string): Promise<void> {
    if (demoMode) { demoDecks = demoDecks.filter((deck) => deck.deck_id !== deckId); return; }
    await request("DELETE", `/decks/${encodeURIComponent(deckId)}`);
  },
  async claimStatus(): Promise<ClaimStatus> {
    if (demoMode) return { can_claim: !demoClaimed, remaining_seconds: demoClaimed ? 3600 : 0, pool_count: 12 };
    return request("GET", "/claim");
  },
  async claimDaily(): Promise<{ message: string; data: { card: CardData | null; reward_type?: string; ability?: { key: string; title: string } }; profile: ProfileData }> {
    if (demoMode) { demoClaimed = true; return { message: "کارت روزانه و یک Ability دریافت شد", data: { card: demoCards[0], ability: { key: "reveal_opponent", title: "👁 مشاهده کارت حریف" } }, profile: await this.profile() }; }
    return request("POST", "/claim");
  },
  async missions(): Promise<MissionData[]> {
    if (demoMode) return [
      { mission_id: "demo-batman", card_id: "demo-batman", card_name: "Batman", name: "برد با هوش", description: "با این کارت 5 برد هوشی بگیر", target: 5, current_progress: 5, progress_percent: 100, completed: true, reward_claimed: false, rarity: "epic", can_claim: true },
      { mission_id: "demo-heisenberg", card_id: "demo-heisenberg", card_name: "Heisenberg", name: "برد کلی", description: "با این کارت 10 بار ببر", target: 10, current_progress: 6, progress_percent: 60, completed: false, reward_claimed: false, rarity: "legend", can_claim: false },
    ];
    return (await request<{ missions: MissionData[] }>("GET", "/missions")).missions;
  },
  async claimMission(missionId: string): Promise<{ message: string; data: { card: CardData | null; mission?: {replayed?: boolean; rewards?: {kind:string;amount:number}[]} } }> {
    if (demoMode) return { message: "پاداش مأموریت دریافت شد", data: { card: { ...demoCards[1], rarity: "legend" } } };
    return request("POST", `/missions/${encodeURIComponent(missionId)}/claim`);
  },
  async cardSkins(cardId: string): Promise<SkinCollection> {
    if (demoMode) return { ok: true, active_skin_id: demoActiveSkin, skins: [
      { skin_id: "demo-night", card_id: cardId, name: "Night Ops", skin_type: "special", image_url: "/card-images/batman.png", price: 150, description: "ظاهر شبانه", unlocked: true },
      { skin_id: "demo-gold", card_id: cardId, name: "Gold Frame", skin_type: "premium", image_url: "/card-images/heisenberg.png", price: 300, description: "قاب طلایی", unlocked: false },
    ] };
    return request("GET", `/cards/${encodeURIComponent(cardId)}/skins`);
  },
  async purchaseSkin(cardId: string, skinId: string): Promise<void> {
    if (demoMode) return;
    await request("POST", `/cards/${encodeURIComponent(cardId)}/skins/${encodeURIComponent(skinId)}/purchase`);
  },
  async activateSkin(cardId: string, skinId: string | null): Promise<void> {
    if (demoMode) { demoActiveSkin = skinId; return; }
    await request("POST", `/cards/${encodeURIComponent(cardId)}/skins/activate`, { skin_id: skinId });
  },
  async fusionPreview(cardIds: string[], retainedCardId: string, targetRarity: "epic" | "legend"): Promise<FusionPreview> {
    if (demoMode) return { ok: true, target_rarity: targetRarity, source_rarity: targetRarity === "epic" ? "normal" : "epic", retained_card_id: retainedCardId, consumed_card_ids: cardIds.filter((id) => id !== retainedCardId), cards: cardIds.map((id) => demoCards.find((card) => card.card_id === id)!).filter(Boolean), xp: targetRarity === "epic" ? 15 : 30 };
    return request("POST", "/fusions/preview", { card_ids: cardIds, retained_card_id: retainedCardId, target_rarity: targetRarity });
  },
  async executeFusion(cardIds: string[], retainedCardId: string, targetRarity: "epic" | "legend"): Promise<{ message: string; data: { card: CardData; consumed_cards: CardData[] }; profile: ProfileData }> {
    if (demoMode) {
      const retainedIndex = demoCards.findIndex((card) => card.card_id === retainedCardId);
      const retained = { ...demoCards[retainedIndex], rarity: targetRarity };
      for (const cardId of cardIds.filter((id) => id !== retainedCardId)) {
        const index = demoCards.findIndex((card) => card.card_id === cardId); if (index >= 0) demoCards.splice(index, 1);
      }
      const updatedIndex = demoCards.findIndex((card) => card.card_id === retainedCardId); if (updatedIndex >= 0) demoCards[updatedIndex] = retained;
      return { message: "Fusion با موفقیت انجام شد", data: { card: retained, consumed_cards: [] }, profile: await this.profile() };
    }
    return requestCardAction("/fusions", { card_ids: cardIds, retained_card_id: retainedCardId, target_rarity: targetRarity });
  },
  async start(cardId: string, difficulty: Difficulty): Promise<FightData> {
    if (demoMode) {
      demoRound = 0;
      const player = demoCards.find((card) => card.card_id === cardId) || demoCards[0];
      return { fight_id: "demo-fight", player_card: player, ai_card: demoCards[2], ai_name: "ASO / تاکتیکی", aso_dialog: "ببینم تا کدام راند دوام می‌آوری.", arena: { arena_id: "neon", name_fa: "برج خاموش", boost_stat: "iq", emoji: "" }, current_round: 1, available_stats: ["power", "speed", "iq", "popularity"] };
    }
    return request("POST", "/solo/start", { player_card_id: cardId, difficulty });
  },
  async round(fightId: string, stat: StatKey): Promise<RoundData> {
    if (!demoMode) return request("POST", "/solo/round", { fight_id: fightId, player_stat: stat });
    demoRound += 1;
    const playerWins = demoRound;
    const gameOver = demoRound >= 2;
    return { round_number: demoRound, player_stat: stat, player_value: 91, player_boost: stat === "iq" ? 8 : 0, player_total: stat === "iq" ? 99 : 91, ai_stat: demoRound === 1 ? "power" : "popularity", ai_value: 88, ai_boost: 0, ai_total: 88, round_winner: "player", player_rounds_won: playerWins, ai_rounds_won: 0, game_over: gameOver, next_round: demoRound + 1, available_stats: ["power", "speed", "iq", "popularity"].filter((item) => item !== stat) as StatKey[], aso_dialog: demoRound === 1 ? "این فقط شروع بود..." : "این نبرد را به خاطر می‌سپارم.", final_result: gameOver ? { winner: "player", aso_dialog: "امروز میدان برای تو بود.", rewards: { coins: 180, score: 240, xp: 90 } } : undefined };
  },
  async soloAbility(fightId: string, abilityKey: string, round: number): Promise<FightData> {
    return request("POST", "/solo/ability", { fight_id: fightId, ability_key: abilityKey, round });
  },
  async soloStatus(fightId: string): Promise<FightData> {
    return request("GET", `/solo/fights/${encodeURIComponent(fightId)}`);
  },
  async quickMatchmaking(variant: QuickState["variant"] = "normal"): Promise<QuickState> {
    if (demoMode) return makeDemoQuick("random_queue");
    return request("POST", "/quick/matchmaking", { variant });
  },
  async createQuickInvite(variant: QuickState["variant"] = "normal"): Promise<QuickState> {
    if (demoMode) return makeDemoQuick("invite_link");
    return request("POST", "/quick/invites", { variant });
  },
  async acceptQuickInvite(token: string): Promise<QuickState> {
    if (demoMode) {
      demoQuick = makeDemoQuick("invite_link");
      demoQuick = { ...demoQuick, status: "accepted", opponent_id: 101, phase: "card_selection", deadline: new Date(Date.now() + 60_000).toISOString() };
      return { ...demoQuick };
    }
    return request("POST", `/quick/invites/${encodeURIComponent(token)}/accept`);
  },
  async quickInviteInfo(token: string): Promise<{variant: QuickState['variant']}> {
    if (demoMode) return {variant:'normal'};
    return request('GET', `/quick/invites/${encodeURIComponent(token)}`);
  },
  async quickStatus(requestId: string): Promise<QuickState> {
    if (demoMode) return advanceDemoQueue();
    return request("GET", `/quick/requests/${encodeURIComponent(requestId)}`);
  },
  async cancelQuick(requestId: string): Promise<QuickState> {
    if (demoMode && demoQuick) return { ...demoQuick, status: "cancelled" };
    return request("POST", `/quick/requests/${encodeURIComponent(requestId)}/cancel`);
  },
  async quickCard(requestId: string, cardId: string): Promise<QuickState> {
    if (demoMode && demoQuick) {
      const card = demoCards.find((item) => item.card_id === cardId) || demoCards[0];
      demoQuick = { ...demoQuick, status: "active", phase: "ability_selection", my_card: card, my_card_locked: true, opponent_card_selected: true, arena: { id: "city", name: "شهر نئون", emoji: "", effects: [{ card_type: "power", stat: "power", delta: 1 }, { card_type: "iq", stat: "iq", delta: 1 }], abilities_enabled: true }, abilities: [{ ability_key: "reveal_opponent", quantity: 1, title: "مشاهده کارت حریف", description: "پیش از انتخاب ویژگی، کارت حریف را می‌بینی." }], deadline: new Date(Date.now() + 30_000).toISOString() };
      return { ...demoQuick };
    }
    return request("POST", `/quick/matches/${encodeURIComponent(requestId)}/card`, { card_id: cardId });
  },
  async quickAbility(requestId: string, abilityKey: string): Promise<QuickState> {
    if (demoMode && demoQuick) {
      demoQuick = { ...demoQuick, phase: "stat_selection", my_ability: abilityKey, my_ability_locked: true, opponent_ability_selected: true, opponent_card: abilityKey === "reveal_opponent" ? demoCards[1] : undefined, allowed_stats: ["power", "speed", "iq", "popularity"], deadline: new Date(Date.now() + 60_000).toISOString() };
      return { ...demoQuick };
    }
    return request("POST", `/quick/matches/${encodeURIComponent(requestId)}/ability`, { ability_key: abilityKey });
  },
  async quickStat(requestId: string, stat: StatKey): Promise<QuickState> {
    if (demoMode && demoQuick) {
      demoQuick = { ...demoQuick, status: "completed", phase: "completed", my_stat: stat, my_stat_locked: true, opponent_stat_selected: true, opponent_card: demoCards[1], report: { winner_id: 1, is_tie: false, breakdown: { "1": { card_name: demoQuick.my_card?.name || "Heisenberg", selected_stat: stat, final_value: stat === "iq" ? 98 : 92 }, "202": { card_name: "Batman", selected_stat: "power", final_value: 85 } } } };
      return { ...demoQuick };
    }
    return request("POST", `/quick/matches/${encodeURIComponent(requestId)}/stat`, { stat });
  },
  async threeMatchmaking(): Promise<ThreeRoundState> {
    return request("POST", "/three-round/matchmaking");
  },
  async createThreeInvite(): Promise<ThreeRoundState> {
    return request("POST", "/three-round/invites");
  },
  async acceptThreeInvite(token: string): Promise<ThreeRoundState> {
    return request("POST", `/three-round/invites/${encodeURIComponent(token)}/accept`);
  },
  async threeStatus(requestId: string): Promise<ThreeRoundState> {
    return request("GET", `/three-round/requests/${encodeURIComponent(requestId)}`);
  },
  async cancelThree(requestId: string): Promise<ThreeRoundState> {
    return request("POST", `/three-round/requests/${encodeURIComponent(requestId)}/cancel`);
  },
  async threeCard(requestId: string, cardId: string): Promise<ThreeRoundState> {
    return request("POST", `/three-round/matches/${encodeURIComponent(requestId)}/card`, { card_id: cardId });
  },
  async threeStat(requestId: string, stat: StatKey): Promise<ThreeRoundState> {
    return request("POST", `/three-round/matches/${encodeURIComponent(requestId)}/stat`, { stat });
  },
  async threeAbility(requestId: string, abilityKey: string, round: number): Promise<ThreeRoundState> {
    return request("POST", `/three-round/matches/${encodeURIComponent(requestId)}/ability`, { ability_key: abilityKey, round });
  },
};

declare global {
  interface Window {
    Telegram?: {
      WebApp?: {
        initData?: string;
        ready(): void;
        expand(): void;
        setHeaderColor?(color: string): void;
        setBackgroundColor?(color: string): void;
        HapticFeedback?: { impactOccurred(style: string): void; notificationOccurred(type: string): void };
      };
    };
  }
}
