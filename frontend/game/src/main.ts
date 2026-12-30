import "./styles.css";
import "./tabletop.css";
import "./citadel.css";
import './avatars.css';
import { avatarLayers } from './avatarView';
import type { ArenaEffect, AchievementBoard, AvatarCatalog, AvatarAppearance, AvatarItem, AbilityShopProduct, ShopCatalog } from './api';
import { ApiError, api, type CardData, type CardPage, type ClaimStatus, type DeckData, type Difficulty, type FightData, type FusionPreview, type MissionData, type ProfileData, type QuickState, type RoundData, type SkinCollection, type StatKey, type ThreeRoundAbilityState, type ThreeRoundState, type UpgradePreview } from "./api";
import { combatCard, duel, playerProgress, portrait, resultCrest, rewardTiles, roundTrack, safe, shopArt, statIcons } from "./presentation";

// Opening the app and genuine input count as activity; polling and rendering do not.
let lastActivityAt = 0;
function observeActivity(): void {
  if (document.visibilityState === 'hidden' || Date.now() - lastActivityAt < 60_000) return;
  lastActivityAt = Date.now();
  void api.activity().catch(() => { lastActivityAt = 0; });
}
for (const name of ['pointerdown', 'keydown'] as const) {
  document.addEventListener(name, event => { if (event.isTrusted) observeActivity(); }, {passive:true});
}

type Screen = "achievements" | "splash" | "onboarding" | "lobby" | "profileHub" | "collection" | "decks" | "progress" | "shop" | "avatars" | "quickMenu" | "quickWait" | "threeMenu" | "threeWait" | "threeMatch" | "threeResult" | "cards" | "quickMatch" | "quickResult" | "battle" | "result";

const state: {
  screen: Screen;
  onboardingStep: number;
  profile?: ProfileData;
  resultProfile?: ProfileData;
  profileStatus: "loading" | "ready" | "error";
  profileError?: string;
  cards: CardData[];
  featuredCards: CardData[];
  selected?: CardData;
  difficulty: Difficulty;
  fight?: FightData;
  lastRound?: RoundData;
  loading: boolean;
  playMode: "solo" | "quick" | "three";
  quick?: QuickState;
  incomingInvite?: string;
  incomingInviteInfo?: {variant: QuickState['variant']};
  three?: ThreeRoundState;
  incomingThreeInvite?: string;
  collection?: CardPage;
  collectionPage: number;
  collectionRarity: string;
  collectionSort: string;
  collectionQuery: string;
  detailCard?: CardData;
  cardDetailSection: "details" | "forms" | "upgrade";
  silverRewardCard?: CardData;
  upgradeRewardCard?: CardData;
  saleReceipt?: string;
  pendingUpgrade?: UpgradePreview;
  pendingCopyFusion?: { cardId: string; target: "epic" | "legend"; requestKey?: string; preview?: { required: number; upgrade_cards_required: number; xp: number; config_version: number } };
  shopQuote?: { quote_id: string; price: number };
  shopQuoteItem?: string;
  abilityShop?: AbilityShopProduct[];
  shopCatalog?: ShopCatalog;
  shopSection?: 'coins' | 'custom';
  selectedCoinPackage?: string;
  abilityShopError?: boolean;
  pendingSale?: { cardId: string; rarity: string; requestKey: string; price: number; config_version: number };
  silverRequestKey?: string;
  decks: DeckData[];
  deckEditor?: { deckId?: string; name: string; cardIds: string[] };
  deleteDeckId?: string;
  claimStatus?: ClaimStatus;
  missions: MissionData[];
  missionReward?: string;
  missionRewardArt?: string;
  rewardCard?: CardData;
  rewardTicket?: boolean;
  rewardAbility?: { key: string; title: string };
  skinPanel?: { cardId: string; data: SkinCollection };
  achievements?: AchievementBoard;
  achievementReceipt?:string;
  avatars?: AvatarCatalog;
  avatarDraft?: AvatarAppearance;
  avatarTab: 'face' | 'frame' | 'background' | 'arenas';
  arenaGallery?: import('./api').ArenaBackground[];
  arenaDetail?: import('./api').ArenaBackground;
  avatarShop: boolean;
  fusion: { target: "epic" | "legend"; cardIds: string[]; retainedId?: string; preview?: FusionPreview };
} = {
  screen: "splash",
  onboardingStep: 0,
  profileStatus: "loading",
  cards: [],
  featuredCards: [],
  difficulty: "medium",
  loading: false,
  playMode: "solo",
  collectionPage: 1,
  collectionRarity: "all",
  collectionSort: "rarity",
  collectionQuery: "",
  cardDetailSection: "details",
  decks: [],
  missions: [],
  avatarTab: 'face',
  avatarShop: false,
  fusion: { target: "epic", cardIds: [] },
};

let quickPollTimer: number | undefined;
let threePollTimer: number | undefined;
let threeMutationVersion = 0;
let threeAbilityMenuOpen = false;
let cardChoiceKey: string | undefined;
let cardChoiceRefreshAt = 0;
const onboardingStorageKey = "telbattle:onboarding:v1";
const threeStorageKey = "telbattle:three-round-request:v1";

const onboardingSlides = [
  {
    eyebrow: "فراخوان میدان",
    title: "فرمانده، نوبت توست",
    body: "سال‌هاست قهرمانان در کارت‌ها خاموش مانده‌اند. میدان دوباره بیدار شده و فقط یک فرمانده می‌تواند قدرت واقعی آن‌ها را آشکار کند.",
    mode: "mentor",
  },
  {
    eyebrow: "قانون اول",
    title: "هر کارت، یک قهرمان است",
    body: "سرعت، محبوبیت، هوش و قدرت چهار مسیر پیروزی‌اند. کارت مناسب را بشناس و ویژگی‌ای را انتخاب کن که حریف در آن نقطه‌ضعف دارد.",
    mode: "stats",
  },
  {
    eyebrow: "راهنمای نبرد",
    title: "سه انتخاب تا پیروزی",
    body: "وارد میدان شو، قهرمانت را انتخاب کن و بهترین ویژگی را در لحظه‌ی درست به کار ببر. هر تصمیم، نتیجه‌ی راند را عوض می‌کند.",
    mode: "guide",
  },
  {
    eyebrow: "آغاز فصل اول",
    title: "افسانه‌ات را بساز",
    body: "کارت جمع کن، دک بساز، مأموریت‌ها را کامل کن و در نبردهای واقعی رتبه‌ات را بالا ببر. میدان منتظر اولین حرکت توست.",
    mode: "ready",
  },
] as const;

const rarityNames = { normal: "نورمال", epic: "اپیک", legend: "لجند" };
const labels: Record<StatKey, { title: string; short: string }> = {
  speed: { title: "سرعت", short: "SPD" },
  popularity: { title: "محبوبیت", short: "POP" },
  iq: { title: "هوش", short: "IQ" },
  power: { title: "قدرت", short: "POW" },
};

const ui = document.querySelector<HTMLDivElement>("#ui-root")!;
const toast = document.querySelector<HTMLDivElement>("#toast")!;
let toastTimer: number | undefined;
let effectTimer: number | undefined;
ui.addEventListener("toggle", event => {
  if (event.target instanceof HTMLDetailsElement && event.target.classList.contains("three-ability-menu")) threeAbilityMenuOpen = event.target.open;
}, true);

function haptic(kind: "light" | "medium" | "success" = "light"): void {
  const feedback = window.Telegram?.WebApp?.HapticFeedback;
  if (!feedback) return;
  if (kind === "success") feedback.notificationOccurred("success");
  else feedback.impactOccurred(kind);
}

function showToast(message: string, kind: "error" | "success" | "info" = "error"): void {
  toast.textContent = message;
  toast.dataset.kind = kind;
  toast.setAttribute("role", kind === "error" ? "alert" : "status");
  toast.setAttribute("aria-live", kind === "error" ? "assertive" : "polite");
  toast.classList.add("toast--visible");
  if (toastTimer !== undefined) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("toast--visible"), 3300);
}

function showEffect(kind: "heart" | "upgrade" | "ability" | "reward" | "victory"): void {
  document.querySelector(".event-effect")?.remove();
  const icon = { heart: "♥", upgrade: "✦", ability: "⚡", reward: "✧", victory: "♛" }[kind];
  const effect = document.createElement("div");
  effect.className = `event-effect event-effect--${kind}`;
  effect.setAttribute("aria-hidden", "true");
  effect.innerHTML = `<span>${icon}</span>${Array.from({ length: 8 }, (_, index) => `<i style="--particle:${index}"></i>`).join("")}`;
  document.body.append(effect);
  if (effectTimer !== undefined) window.clearTimeout(effectTimer);
  effectTimer = window.setTimeout(() => effect.remove(), 1350);
}

ui.addEventListener("error", event => {
  if (event.target instanceof HTMLImageElement) event.target.hidden = true;
}, true);

let lastBattleMarkup = "";

function renderBattleScreen(markup: string, sameScreen: boolean): void {
  // Polling must not replace the scroll container while a player is scrolling.
  if (sameScreen && markup === lastBattleMarkup) return;
  lastBattleMarkup = markup;
  const existing = sameScreen ? ui.querySelector<HTMLElement>(".screen") : null;
  if (!existing) {
    ui.innerHTML = markup;
    return;
  }
  const template = document.createElement("template");
  template.innerHTML = markup;
  const replacement = template.content.firstElementChild;
  if (replacement) existing.replaceChildren(...Array.from(replacement.childNodes));
}

let accountRestrictedText = '';
window.addEventListener('account-restricted', ((event: CustomEvent<string>) => {
  accountRestrictedText = event.detail || 'این حساب موقتاً قابل بازی نیست.';
  stopQuickPolling();
  stopThreePolling();
  render();
}) as EventListener);

function render(): void {
  if (accountRestrictedText) {
    ui.innerHTML = `<section class="screen"><div class="glass-panel" style="margin:32px 16px;padding:24px"><h2>حساب محدود شده</h2><p>${escapeHtml(accountRestrictedText)}</p><p>پس از رفع محدودیت، مینی‌اپ را دوباره باز کن.</p></div></section>`;
    return;
  }
  const sameScreen = ui.dataset.screen === state.screen;
  if (state.screen !== "cards") cardChoiceKey = undefined;
  const screenScroll = sameScreen ? ui.querySelector<HTMLElement>(".screen")?.scrollTop ?? 0 : 0;
  const scrollSelectors = [".hub-scroll", ".card-grid", ".deck-picker", ".fusion-grid", ".card-sheet", ".three-ability-menu .ability-list"];
  const scrollPositions = sameScreen ? scrollSelectors.map(selector => ui.querySelector<HTMLElement>(selector)?.scrollTop ?? 0) : [];
  ui.dataset.screen = state.screen;
  document.body.dataset.appScreen = state.screen;
  if (state.screen === "splash") ui.innerHTML = splashTemplate();
  if (state.screen === "onboarding") ui.innerHTML = onboardingTemplate();
  if (state.screen === "lobby") ui.innerHTML = lobbyTemplate();
  if (state.screen === "profileHub") ui.innerHTML = profileHubTemplate();
  if (state.screen === "collection") ui.innerHTML = collectionTemplate();
  if (state.screen === "decks") ui.innerHTML = decksTemplate();
  if (state.screen === "achievements") ui.innerHTML = achievementsTemplate();
  if (state.screen === "progress") ui.innerHTML = progressTemplate();
  if (state.screen === "shop") ui.innerHTML = shopTemplate();
  if (state.screen === 'shop') ui.querySelector('.hub-scroll')?.insertAdjacentHTML('afterbegin', avatarShopLinks());
  if (state.screen === 'avatars') ui.innerHTML = avatarsTemplate();
  if (state.screen === "quickMenu") ui.innerHTML = quickMenuTemplate();
  if (state.screen === "quickWait") ui.innerHTML = quickWaitTemplate();
  if (state.screen === "threeMenu") ui.innerHTML = threeMenuTemplate();
  if (state.screen === "threeWait") ui.innerHTML = threeWaitTemplate();
  if (state.screen === "threeMatch") renderBattleScreen(threeMatchTemplate(), sameScreen);
  if (state.screen === "threeResult") ui.innerHTML = threeResultTemplate();
  if (state.screen === "cards") renderBattleScreen(cardsTemplate(), sameScreen);
  if (state.screen === "quickMatch") renderBattleScreen(quickMatchTemplate(), sameScreen);
  if (state.screen === "quickResult") ui.innerHTML = quickResultTemplate();
  if (state.screen === "battle") renderBattleScreen(battleTemplate(), sameScreen);
  if (state.screen === "result") ui.innerHTML = resultTemplate();
  scrollSelectors.forEach((selector, index) => {
    const element = ui.querySelector<HTMLElement>(selector);
    if (element) element.scrollTop = scrollPositions[index] ?? 0;
  });
  const screen = ui.querySelector<HTMLElement>(".screen");
  if (screen) screen.scrollTop = screenScroll;
  loadVisibleProfileAvatar();
}

function splashTemplate(): string {
  return `<section class="splash-screen" aria-label="در حال ورود به TelBattle Arena">
    <div class="splash-screen__veil" aria-hidden="true"></div>
    <header class="splash-brand">
      <span class="splash-brand__sigil" aria-hidden="true">
        <svg viewBox="0 0 48 48"><path d="M14 10h20l6 8-16 21L8 18l6-8Z"/><path d="m15 18 9-5 9 5-9 13-9-13Z"/></svg>
      </span>
      <span>یک میدان. هزار افسانه.</span>
    </header>
    <div class="splash-copy">
      <p class="splash-copy__chapter">CHAPTER 01 · AWAKENING</p>
      <h1><span>TelBattle</span> Arena</h1>
      <p>قهرمانت را انتخاب کن؛ سرنوشت میدان با اولین کارت تو آغاز می‌شود.</p>
    </div>
    <footer class="splash-loading" role="status" aria-live="polite">
      <div>در حال دریافت اطلاعات بازیکن…</div>
      <progress aria-label="در حال ورود"></progress>
    </footer>
  </section>`;
}

function onboardingVisual(mode: typeof onboardingSlides[number]["mode"]): string {
  if (mode === "mentor") {
    return `<div class="onboarding-mentor" aria-hidden="true"></div>`;
  }
  if (mode === "stats") {
    return `<div class="onboarding-stats" aria-hidden="true">
      <span class="stat-orb stat-orb--power"><b>POW</b><small>قدرت</small></span>
      <span class="stat-orb stat-orb--speed"><b>SPD</b><small>سرعت</small></span>
      <span class="stat-orb stat-orb--iq"><b>IQ</b><small>هوش</small></span>
      <span class="stat-orb stat-orb--pop"><b>POP</b><small>محبوبیت</small></span>
    </div>`;
  }
  if (mode === "guide") {
    return `<div class="onboarding-guide" aria-label="مراحل نبرد">
      <article><span>۱</span><div><b>ورود به میدان</b><small>حالت نبرد را انتخاب کن</small></div></article>
      <i aria-hidden="true"></i>
      <article><span>۲</span><div><b>انتخاب قهرمان</b><small>کارت مناسب زمین را بردار</small></div></article>
      <i aria-hidden="true"></i>
      <article><span>۳</span><div><b>ضربه‌ی نهایی</b><small>بهترین ویژگی را بازی کن</small></div></article>
    </div>`;
  }
  return `<div class="onboarding-ready" aria-hidden="true">
    <span class="onboarding-ready__card onboarding-ready__card--one"></span>
    <span class="onboarding-ready__card onboarding-ready__card--two"></span>
    <span class="onboarding-ready__card onboarding-ready__card--three"></span>
    <span class="onboarding-ready__sigil">T</span>
  </div>`;
}

function onboardingTemplate(): string {
  const slide = onboardingSlides[state.onboardingStep] || onboardingSlides[0];
  const isLast = state.onboardingStep === onboardingSlides.length - 1;
  return `<section class="onboarding-screen onboarding-screen--${slide.mode}" aria-label="معرفی TelBattle، مرحله ${state.onboardingStep + 1} از ${onboardingSlides.length}">
    <div class="onboarding-screen__art" aria-hidden="true"></div>
    <header class="onboarding-topbar">
      <span class="onboarding-logo"><b>T</b><small>TELBATTLE</small></span>
      <button data-action="onboarding-skip" aria-label="رد کردن معرفی">رد کردن</button>
    </header>
    <div class="onboarding-visual">${onboardingVisual(slide.mode)}</div>
    <div class="story-panel">
      ${slide.mode === "mentor" ? `<div class="story-speaker"><span>راهنمای شما</span><strong>استاد رادمان</strong></div>` : ""}
      <p class="eyebrow">${slide.eyebrow}</p>
      <h1>${slide.title}</h1>
      <p class="story-panel__body">${slide.body}</p>
      <div class="story-progress" aria-label="پیشرفت معرفی">${onboardingSlides.map((_, index) => `<i class="${index === state.onboardingStep ? "is-active" : index < state.onboardingStep ? "is-done" : ""}"></i>`).join("")}</div>
      <div class="story-actions">
        ${state.onboardingStep > 0 ? `<button class="story-back" data-action="onboarding-back" aria-label="مرحله قبل">←</button>` : `<span></span>`}
        <button class="primary-button story-next" data-action="onboarding-next">${isLast ? "ورود به میدان" : "ادامه"}<span class="button-arrow" aria-hidden="true">←</span></button>
      </div>
    </div>
  </section>`;
}

function onboardingSeen(): boolean {
  try { return localStorage.getItem(onboardingStorageKey) === "done"; }
  catch { return false; }
}

function finishOnboarding(): void {
  try { localStorage.setItem(onboardingStorageKey, "done"); } catch { /* Storage may be unavailable in private mode. */ }
  state.screen = "lobby";
  state.onboardingStep = 0;
  haptic("success");
  render();
}

function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function formatDuration(totalSeconds = 0): string {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (hours) return `${hours} ساعت و ${minutes} دقیقه`;
  if (minutes) return `${minutes} دقیقه`;
  return "کمتر از یک دقیقه";
}

function navIcon(kind: "game" | "cards" | "decks" | "progress" | "shop"): string {
  const paths = {
    game: '<path d="m4 3 4 1 11 13-3 3L4 7V3Zm16 0-4 1-3 4M4 17l5-6M8 20l3-4M14 16l6 5M10 16l-6 5"/>',
    cards: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="m9 8 3-2 3 2-3 4-3-4Z"/>',
    decks: '<path d="m6 4 12 3-12 3-3-3 3-3Z"/><path d="m3 12 3 3 12-3M3 17l3 3 12-3"/>',
    progress: '<path d="M7 3h10v6a5 5 0 0 1-10 0V3Zm0 2H3v3a4 4 0 0 0 4 4m10-7h4v3a4 4 0 0 1-4 4M12 14v6m-5 1h10"/>',
    shop: '<path d="m14 3 7 7-3 3-7-7 3-3Zm-2 5-8 9a2 2 0 0 0 3 3l8-9M3 22h18"/>',
  };
  return `<svg viewBox="0 0 24 24" aria-hidden="true">${paths[kind]}</svg>`;
}

function lobbyIcon(kind: "heart" | "coin" | "cards" | "decks" | "quick" | "solo" | "shield" | "arrow"): string {
  const paths = {
    heart: '<path d="M12 20.2 4.8 13a4.7 4.7 0 0 1 6.6-6.7l.6.6.6-.6a4.7 4.7 0 1 1 6.6 6.7L12 20.2Z"/>',
    coin: '<circle cx="12" cy="12" r="8.5"/><path d="M14.8 8.8c-.7-.7-1.6-1-2.8-1-1.5 0-2.7.7-2.7 1.8 0 2.9 5.5 1.2 5.5 4.2 0 1.3-1.2 2.2-2.9 2.2-1.3 0-2.4-.4-3.1-1.2M12 6.2v11.6"/>',
    cards: '<rect x="6" y="4" width="12" height="16" rx="2"/><path d="m9.5 10 2.5-2 2.5 2-2.5 3-2.5-3ZM4 7.5v9"/>',
    decks: '<path d="m5 6 7-3 7 3-7 3-7-3Z"/><path d="m5 11 7 3 7-3M5 16l7 3 7-3"/>',
    quick: '<path d="m13 2-7 11h5l-1 9 8-12h-5V2Z"/>',
    solo: '<path d="M12 3 5 6v5c0 4.6 2.9 8.1 7 10 4.1-1.9 7-5.4 7-10V6l-7-3Z"/><path d="m9 12 2 2 4-5"/>',
    shield: '<path d="M12 3 5 6v5c0 4.6 2.9 8.1 7 10 4.1-1.9 7-5.4 7-10V6l-7-3Z"/>',
    arrow: '<path d="M19 12H5m6-6-6 6 6 6"/>',
  };
  return `<svg viewBox="0 0 24 24" aria-hidden="true">${paths[kind]}</svg>`;
}

function bottomNav(active?: "game" | "cards" | "decks" | "progress" | "shop"): string {
  const items: Array<["game" | "cards" | "decks" | "progress" | "shop", string, string]> = [
    ["game", "بازی", "hub-game"],
    ["cards", "کارت‌ها", "open-collection"],
    ["decks", "دک‌ها", "hub-decks"],
    ["progress", "پیشرفت", "hub-progress"],
    ["shop", state.profile?.progression_v2_enabled ? "فروشگاه" : "کارگاه", "hub-shop"],
  ];
  return `<nav class="hub-nav glass-panel" aria-label="مرکز بازیکن">
    ${items.map(([key, label, action]) => `<button data-action="${action}" class="${active === key ? "is-active" : ""}" aria-current="${active === key ? "page" : "false"}">${navIcon(key)}<span>${label}</span></button>`).join("")}
  </nav>`;
}

function resourceHud(): string {
  const p = state.profile;
  const xp = p?.current_xp ?? 0;
  const needed = p?.xp_to_next_level ?? 0;
  const percent = needed > 0 ? Math.min(100, Math.round((xp / needed) * 100)) : 100;
  const pending = state.profileStatus === "loading" && !p;
  const value = (amount?: number) => pending ? "…" : amount === undefined ? "—" : amount.toLocaleString("fa-IR");
  return `<header class="hub-hud glass-panel">
    <button class="hub-avatar" data-action="open-profile" aria-label="نمایش پروفایل ${escapeHtml(p?.first_name || "بازیکن")}">${profileAvatar(p)}<i aria-hidden="true"></i></button>
    <div class="hub-level"><span><span><small>فرمانده</small><strong>${escapeHtml(p?.first_name || "بازیکن")}</strong></span><span><b>LV ${p?.level ?? 1}</b><small>${p?.progression_v2_enabled ? "" : escapeHtml(p?.current_tier ?? "Bronze")}</small></span></span><i><b style="width:${percent}%"></b></i></div>
    <div class="hub-resources">
      <span class="hub-resource hub-heart">${lobbyIcon("heart")}<span><small>جان</small><b dir="ltr">${p ? `${p.hearts}/${p.max_hearts}` : value()}</b></span></span>
      <span class="hub-resource hub-coin">${lobbyIcon("coin")}<span><small>سکه</small><b>${value(p?.coins)}</b></span></span>
      <span class="hub-resource hub-cards">${lobbyIcon("cards")}<span><small>کارت</small><b>${value(p?.counts?.cards)}</b></span></span>
      <span class="hub-resource hub-decks">${lobbyIcon("decks")}<span><small>دک</small><b>${value(p?.counts?.decks)}</b></span></span>
    </div>
  </header>${profileStatusNotice()}`;
}

function profileAvatar(p?: ProfileData): string {
  const url = p?.avatar?.image_url;
  return url && !url.startsWith("/api/v1/avatar/")
    ? `<img class="avatar-hud-img" src="${escapeHtml(url)}" alt="آواتار بازیکن">`
    : escapeHtml((p?.first_name || "T").slice(0, 1));
}

function loadVisibleProfileAvatar(): void {
  if (state.loading) return;
  const profile = state.profile;
  const avatar = profile?.avatar;
  const selector = ".hub-avatar, .profile-avatar";
  if (!avatar?.image_url?.startsWith("/api/v1/avatar/") || !ui.querySelector(selector)) return;
  void api.loadProfileAvatar(avatar).then(() => {
    if (state.profile !== profile || !avatar.image_url) return;
    for (const button of ui.querySelectorAll(selector)) {
      button.firstChild?.remove();
      button.insertAdjacentHTML("afterbegin", profileAvatar(profile));
    }
  });
}

function profileStatusNotice(): string {
  if (state.profileStatus === "loading" && !state.profile) {
    return `<div class="profile-sync-note" role="status">در حال همگام‌سازی اطلاعات بازیکن…</div>`;
  }
  if (state.profileStatus !== "error") return "";
  return `<div class="profile-auth-error" role="alert"><p>${escapeHtml(state.profileError || "اطلاعات بازیکن دریافت نشد.")}</p><button data-action="retry-profile">تلاش دوباره</button></div>`;
}

function rareEditionBadge(serial:number):string {
  if(serial>10)return '';
  const tier=serial===1?'first':serial===2?'second':serial===3?'third':'top10';
  const label=serial===1?'👑 نسخهٔ اول':serial===2?'🥈 نسخهٔ دوم':serial===3?'🥉 نسخهٔ سوم':'🌟 نسخهٔ ممتاز #'+serial.toLocaleString('fa-IR');
  return `<span class="rare-edition rare-edition--${tier}">${label}</span>`;
}

function rareCollectionTemplate(profile?:ProfileData):string {
  const cards=profile?.rare_collection || (profile?.rare_showcase?[profile.rare_showcase]:[]);
  if(!cards.length)return '';
  return `<section class="rare-collection glass-panel"><h3>🌟 کلکسیون کمیاب <small>${cards.length.toLocaleString('fa-IR')} / ۱۰</small></h3>${cards.map(card=>`<article class="rare-instance"><b dir="auto">${escapeHtml(card.name)} <bdi>#${card.serial.toLocaleString('fa-IR')}</bdi></b>${rareEditionBadge(card.serial)}<button class="secondary-button" data-action="rare-proof" data-value="${escapeHtml(card.proof_code)}">استعلام مالکیت</button><button class="secondary-button" data-action="rare-unpin" data-value="${escapeHtml(card.proof_code)}">برداشتن از کلکسیون کمیاب</button></article>`).join('')}</section>`;
}

function medalTemplate(profile?:ProfileData):string {
  const medal=profile?.selected_medal;
  return medal ? `<article class="profile-medal glass-panel" aria-label="مدال پروفایل">${medal.image_url?`<img src="${escapeHtml(medal.image_url)}" alt="${escapeHtml(medal.title)}" style="width:72px;height:72px;object-fit:contain">`:''}<h3>${escapeHtml(medal.emoji)} ${escapeHtml(medal.title)}</h3></article>` : '';
}

function achievementsTemplate():string {
  const data=state.achievements;
  return `<section class="screen hub-screen progress-screen">${resourceHud()}<div class="hub-scroll"><header class="hub-title"><h1>🏅 اچیومنت‌ها</h1></header><p>هر اچیومنت مستقل است. بعد از کامل‌کردن شرط، دریافت را بزن؛ مدال‌های دریافت‌شده را می‌توانی روی پروفایلت بگذاری.</p>${state.achievementReceipt?`<article class="mission-card glass-panel" role="status"><p style="white-space:pre-wrap">${escapeHtml(state.achievementReceipt)}</p></article>`:''}${data?.selected?`<button class="secondary-button" data-action="select-medal" ${state.loading?'disabled':''}>برداشتن مدال پروفایل</button>`:''}${!data?'<p>در حال دریافت…</p>':data.achievements.map(a=>`<article class="mission-card glass-panel"><header><h2>${escapeHtml(a.emoji)} ${escapeHtml(a.title)}</h2>${a.image_url?`<img src="${escapeHtml(a.image_url)}" alt="مدال" style="width:72px;height:72px;object-fit:contain">`:''}</header><p>${escapeHtml(a.description)}</p>${a.goals.map(g=>`<p>${escapeHtml(g.label)}: <bdi>${g.current} / ${g.target}</bdi></p>`).join('')}<p>🎁 ${escapeHtml(a.reward_text)}</p>${a.owned?`<button data-action="select-medal" data-id="${escapeHtml(a.id)}" ${state.loading||data.selected?.id===a.id?'disabled':''}>${data.selected?.id===a.id?'روی پروفایل':'نمایش روی پروفایل'}</button>`:a.can_claim?`<button data-action="claim-achievement" data-id="${escapeHtml(a.id)}" ${state.loading?'disabled':''}>دریافت جایزه و مدال</button>`:'<p>در حال انجام</p>'}</article>`).join('')||'<p class="empty-state">هنوز اچیومنتی منتشر نشده است.</p>'}<button class="secondary-button" data-action="hub-progress">بازگشت به پیشرفت</button></div>${bottomNav('progress')}</section>`;
}

async function openAchievements():Promise<void>{
  if(state.loading)return;state.loading=true;state.screen='achievements';render();
  try{state.achievements=await api.achievements(()=>{if(state.screen==='achievements')render();});}
  catch(error){showToast(error instanceof Error?error.message:'دریافت اچیومنت‌ها انجام نشد');}
  finally{state.loading=false;render();}
}

async function achievementAction(kind:'claim'|'select',id:string|null):Promise<void>{
  if(state.loading)return;state.loading=true;render();
  try{state.achievements=kind==='claim'?await api.claimAchievement(id!):await api.selectMedal(id);state.achievementReceipt=state.achievements.message;await refreshProfile();haptic('success');}
  catch(error){showToast(error instanceof Error?error.message:'انجام نشد');}
  finally{state.loading=false;render();}
}

function faceOfferTemplate(face:NonNullable<AvatarCatalog['face_offers']>[number],preview:AvatarAppearance):string{
 return `<article class="avatar-option">${avatarLayers({...preview,face})}<h3>${escapeHtml(face.name)}</h3><p>${face.price.toLocaleString('fa-IR')} سکه</p><button data-action="v2-quote" data-value="avatar:${escapeHtml(face.item_id)}" ${state.loading||!state.profile?.progression_v2_enabled?'disabled':''}>خرید چهره</button></article>`;
}

function profileHubTemplate(): string {
  const p = state.profile;
  const stats = p?.stats || {};
  const wins = Number(stats.wins ?? stats.total_wins ?? 0);
  const losses = Number(stats.losses ?? stats.total_losses ?? 0);
  const fights = Number(stats.total_fights ?? stats.total ?? wins + losses);
  const claimText = p?.claim?.pool_exhausted ? "کارت Normal برای Claim در کاتالوگ موجود نیست" : p?.claim?.can_claim ? "کارت روزانه آماده دریافت است" : `Claim بعدی: ${formatDuration(p?.claim?.remaining_seconds)}`;
  return `
    <section class="screen hub-screen profile-hub-screen">
      ${resourceHud()}
      <div class="hub-scroll">
        <header class="hub-title"><div><p class="eyebrow">PLAYER HUB</p><h1>مرکز فرمانده</h1></div>${p?.progression_v2_enabled ? "" : `<span class="tier-badge">${escapeHtml(p?.current_tier ?? "Bronze")} · ${p?.tier_points ?? 0} TP</span>`}</header>
        <article class="profile-card glass-panel">
          <button class="profile-avatar" data-action="open-avatars" aria-label="شخصی‌سازی آواتار">${profileAvatar(p)}</button>
          <div><small>فرمانده</small><h2>${escapeHtml(p?.first_name || "بازیکن")}</h2><p dir="ltr">${p?.username ? `@${escapeHtml(p.username)}` : "TelBattle Player"}</p></div>
          <strong>${(p?.total_score ?? 0).toLocaleString("fa-IR")}<small>امتیاز</small></strong>
        </article>
        ${p?.profile_card ? `<section class="rare-collection glass-panel"><h3>🎴 کارت منتخب</h3>
          <article class="rare-instance"><bdi>${escapeHtml(p.profile_card.name)}</bdi> · ${rarityNames[p.profile_card.rarity]}
          <button class="secondary-button" data-action="profile-card-remove">برداشتن از پروفایل</button></article></section>` : ''}
        ${rareCollectionTemplate(p)}
        ${medalTemplate(p)}
        <div class="profile-metrics">
          <article><small>نبردها</small><strong>${fights.toLocaleString("fa-IR")}</strong></article>
          <article><small>برد</small><strong class="positive">${wins.toLocaleString("fa-IR")}</strong></article>
          <article><small>باخت</small><strong class="negative">${losses.toLocaleString("fa-IR")}</strong></article>
        </div>
        <article class="progress-card glass-panel">
          <div><span>Level ${p?.level ?? 1}</span><strong dir="ltr">${p?.current_xp ?? 0} / ${p?.xp_to_next_level ?? 0} XP</strong></div>
          <i><b style="width:${p?.xp_to_next_level ? Math.min(100, ((p.current_xp || 0) / p.xp_to_next_level) * 100) : 100}%"></b></i>
        </article>
        <div class="hub-summary-list">
          <button data-action="open-collection"><span>کلکسیون کارت‌ها<small>${p?.counts?.cards ?? 0} کارت در اختیار داری</small></span><b>←</b></button>
          <button data-action="hub-decks"><span>دک‌های من<small>${p?.counts?.decks ?? 0} دک ساخته شده</small></span><b>←</b></button>
          <button data-action="hub-progress"><span>پاداش‌ها و مأموریت‌ها<small>${p?.counts?.missions_ready ?? 0} پاداش آماده · ${claimText}</small></span><b>←</b></button>
        </div>
        ${p && p.hearts < p.max_hearts ? `<p class="heart-timer">بازیابی جان‌ها: ${formatDuration(p.heart_reset_seconds)}</p>` : ""}
      </div>
      ${bottomNav()}
    </section>`;
}

function collectionTemplate(): string {
  const page = state.collection;
  const cards = (page?.cards || []).map((card) => `
    <button class="collection-card rarity-${escapeHtml(card.rarity)}" data-action="card-detail" data-id="${escapeHtml(card.card_id)}">
      <span class="collection-card__art" style="background-image:url('${escapeHtml(card.image_url)}')"></span>
      <span class="collection-card__body"><small>${escapeHtml(card.rarity.toUpperCase())}${card.origin==="custom" ? " · سفارشی" : ""}${card.inventory ? ` · ×${Object.values(card.inventory).reduce((sum, count) => sum + count, 0)}` : ""}</small><strong dir="auto">${escapeHtml(card.display_name || card.name)}</strong>${cardStatStrip(card)}</span>
      ${card.is_in_cooldown ? '<i class="cooldown-badge">COOLDOWN</i>' : ""}
    </button>`).join("");
  const detail = state.detailCard ? cardDetailSheet(state.detailCard) : state.skinPanel ? skinsSheet() : "";
  return `
    <section class="screen hub-screen collection-screen">
      ${resourceHud()}
      <div class="hub-scroll">
        <header class="hub-title"><div><p class="eyebrow">COLLECTION</p><h1>کارت‌های من</h1></div><strong>${page?.total ?? state.profile?.counts?.cards ?? 0}</strong></header>
        <div class="collection-tools glass-panel">
          <label class="search-field"><span class="sr-only">جستجوی کارت</span><input id="collection-query" value="${escapeHtml(state.collectionQuery)}" placeholder="نام کارت را جستجو کن" autocomplete="off"></label>
          <div>
            <label><span>کمیابی</span><select id="collection-rarity"><option value="all">همه کارت‌ها</option><option value="normal" ${state.collectionRarity === "normal" ? "selected" : ""}>معمولی</option><option value="rare" ${state.collectionRarity === "rare" ? "selected" : ""}>کمیاب</option><option value="epic" ${state.collectionRarity === "epic" ? "selected" : ""}>حماسی</option><option value="legend" ${state.collectionRarity === "legend" ? "selected" : ""}>افسانه‌ای</option></select></label>
            <label><span>مرتب‌سازی</span><select id="collection-sort"><option value="rarity">کمیابی</option><option value="score" ${state.collectionSort === "score" ? "selected" : ""}>امتیاز کل</option><option value="speed" ${state.collectionSort === "speed" ? "selected" : ""}>سرعت</option><option value="popularity" ${state.collectionSort === "popularity" ? "selected" : ""}>محبوبیت</option><option value="iq" ${state.collectionSort === "iq" ? "selected" : ""}>هوش</option><option value="power" ${state.collectionSort === "power" ? "selected" : ""}>قدرت</option><option value="name" ${state.collectionSort === "name" ? "selected" : ""}>نام</option></select></label>
          </div>
        </div>
        ${state.saleReceipt ? `<p class="collection-sale-receipt glass-panel" role="status">${escapeHtml(state.saleReceipt)}</p>` : ""}
        <div class="collection-grid" aria-live="polite">${state.loading ? skeletons() : cards || '<p class="empty-state">کارتی با این مشخصات پیدا نشد.</p>'}</div>
        ${page && page.page_count > 1 ? `<div class="pager"><button data-action="collection-page" data-page="${page.page - 1}" ${page.page <= 1 ? "disabled" : ""}>قبلی</button><span>صفحه ${page.page} از ${page.page_count}</span><button data-action="collection-page" data-page="${page.page + 1}" ${page.page >= page.page_count ? "disabled" : ""}>بعدی</button></div>` : ""}
      </div>
      ${bottomNav("cards")}
      ${detail}
    </section>`;
}

function cardDetailSheet(card: CardData): string {
  const stats: Array<[string, number]> = [["سرعت", card.speed], ["محبوبیت", card.popularity], ["هوش", card.iq], ["قدرت", card.power]];
  const upgrade = card.upgrade;
  const pending = state.pendingUpgrade?.card_id === card.card_id ? state.pendingUpgrade : undefined;
  const counts = card.inventory || {};
  const forms = (["normal", "epic", "legend"] as const).filter((rarity) => (counts[rarity] || 0) > 0);
  const displayCard = state.profile?.profile_card;
  const pinned = displayCard?.card_id === card.card_id && displayCard.rarity === card.rarity;
  const formControls = forms.map((rarity) => `<button class="card-form-option ${rarity === card.rarity ? "is-active" : ""}" data-action="activate-card-form" data-value="${rarity}" aria-pressed="${rarity === card.rarity}" ${rarity === card.rarity || state.loading ? "disabled" : ""}><span><strong>${rarityNames[rarity]}</strong><small dir="ltr">${rarity.toUpperCase()} · ×${counts[rarity]}</small></span><b>${rarity === card.rarity ? "فرم فعال ✓" : "فعال کردن"}</b></button>`).join("");
  const copyFusionControls = ([{ source: "normal", target: "epic" }, { source: "epic", target: "legend" }] as const)
    .filter(({ source }) => (counts[source] || 0) > 0)
    .map(({ source, target }) => `<article class="card-upgrade-option"><header><strong>${rarityNames[source]} ← ${rarityNames[target]}</strong><small>موجودی ${rarityNames[source]}: ${counts[source]}</small></header><p>${state.profile?.progression_v2_enabled ? `مصرف نسخه‌های ${rarityNames[source]} برای ساخت یک ${rarityNames[target]}؛ هزینه در مرحلهٔ بعد نمایش داده می‌شود.` : `۳ نسخهٔ ${rarityNames[source]} مصرف می‌شود و یک ${rarityNames[target]} می‌گیری.`}</p><button class="secondary-button" data-action="ask-copy-fusion" data-value="${target}" ${(!state.profile?.progression_v2_enabled && (counts[source] || 0) < 3) || state.loading ? "disabled" : ""}>پیش‌نمایش ارتقا به ${rarityNames[target]}</button></article>`).join("");
  const pendingCopies = state.pendingCopyFusion?.cardId === card.card_id ? state.pendingCopyFusion : undefined;
  const upgradeControl = state.profile?.progression_v2_enabled ? "" : upgrade?.ok
    ? `<button class="primary-button" data-action="preview-upgrade" ${upgrade.blocked_by_match || !upgrade.can_afford || state.loading ? "disabled" : ""}>ارتقا به <b dir="ltr">${escapeHtml(upgrade.to_rarity?.toUpperCase())}</b> · ${Number(upgrade.price || 0).toLocaleString("fa-IR")} سکه</button>
       ${upgrade.blocked_by_match ? '<p class="sheet-warning">تا پایان مسابقه امکان ارتقا وجود ندارد.</p>' : !upgrade.can_afford ? '<p class="sheet-warning">سکه کافی برای این ارتقا نداری.</p>' : ""}`
    : `<p class="upgrade-unavailable">${escapeHtml(upgrade?.error || "این کارت قابل ارتقا نیست.")}</p>`;
  const confirm = pending?.ok ? `<div class="upgrade-confirm" role="alertdialog" aria-label="تأیید ارتقای کارت">
    <strong>ارتقای نهایی را تأیید می‌کنی؟</strong>
    <p><span dir="ltr">${escapeHtml(pending.from_rarity?.toUpperCase())}</span> به <span dir="ltr">${escapeHtml(pending.to_rarity?.toUpperCase())}</span> · ${Number(pending.price || 0).toLocaleString("fa-IR")} سکه · ${pending.xp} XP</p>
    <div><button class="secondary-button" data-action="cancel-upgrade">انصراف</button><button class="primary-button" data-action="confirm-upgrade" ${state.loading ? "disabled" : ""}>${state.loading ? "در حال انجام…" : "تأیید ارتقا"}</button></div>
  </div>` : "";
  return `<div class="sheet-backdrop" data-action="close-card-detail"></div>
    <aside class="card-sheet glass-panel" role="dialog" aria-modal="true" aria-label="جزئیات کارت">
      <button class="sheet-close" data-action="close-card-detail" aria-label="بستن" ${state.loading ? 'disabled' : ''}>×</button>
      <div class="card-sheet__hero" style="background-image:url('${escapeHtml(card.image_url)}')"></div>
      <div class="card-sheet__content">
        <p class="eyebrow">فرم فعال: <bdi>${escapeHtml(card.rarity.toUpperCase())}</bdi>${card.origin==="custom" ? " · سفارشی" : ""}</p>
        <h2 dir="auto">${escapeHtml(card.display_name || card.name)}</h2>
        ${state.upgradeRewardCard?.card_id === card.card_id ? `<div class="card-upgrade-reward">${rewardReveal(state.upgradeRewardCard, undefined, 'کارت ارتقایافته')}</div>` : ""}
        <nav class="card-detail-tabs" aria-label="بخش‌های کارت">${([['details', 'مشخصات'], ['forms', 'فرم فعال'], ['upgrade', 'ارتقا']] as const).map(([section, title]) => `<button data-action="card-detail-section" data-value="${section}" aria-pressed="${state.cardDetailSection === section}" ${state.loading ? "disabled" : ""}>${title}</button>`).join('')}</nav>
        ${state.cardDetailSection === 'details' ? `<section class="card-detail-panel" aria-label="مشخصات کارت">
        ${card.rare_instance ? `<section class="rare-instance" aria-label="نسخهٔ Rare"><p>${rareEditionBadge(card.rare_instance.serial)}مالک فعلی: ${escapeHtml(card.rare_instance.owner_name)}</p><p>تعداد کل کارت‌ها: ${card.rare_instance.supply?.toLocaleString('fa-IR') ?? '—'}</p><label>نسخهٔ نمایشی<select id="rare-copy" ${state.loading?'disabled':''}>${card.rare_instance.serials.map(serial=>`<option value="${serial}" ${serial===card.rare_instance!.serial?'selected':''}>#${serial}</option>`).join('')}</select></label><button class="secondary-button" data-action="rare-pin" ${state.loading?'disabled':''}>نمایش این نسخه در پروفایل</button>${card.rare_instance.featured ? `<button class="secondary-button" data-action="rare-unpin" data-value="${escapeHtml(card.rare_instance.proof_code)}">برداشتن از کلکسیون کمیاب</button>` : ""}<button class="secondary-button" data-action="rare-proof" data-value="${escapeHtml(card.rare_instance.proof_code)}">استعلام مالکیت</button></section>` : ''}
        ${card.origin !== 'custom' && forms.some(form => form === card.rarity) ? `<button class="secondary-button" data-action="${pinned ? 'profile-card-remove' : 'profile-card-pin'}" ${state.loading ? 'disabled' : ''}>${pinned ? 'برداشتن از پروفایل' : '🎴 نمایش در پروفایل'}</button>` : ''}
        <p class="card-biography">${escapeHtml(card.biography || "زندگینامه‌ای ثبت نشده است.")}</p>
        <div class="card-stat-list">${stats.map(([name, value]) => `<span><small>${name}</small><strong>${value}</strong></span>`).join("")}</div>
        <div class="card-meta"><span>نوع: <b dir="ltr">${escapeHtml(card.card_type || "—")}</b></span><span>Ability: <b>${escapeHtml(card.abilities?.join("، ") || "ندارد")}</b></span></div>
        ${card.is_in_cooldown ? '<p class="sheet-warning">این کارت در Cooldown است.</p>' : ""}
        ${card.origin!=="custom" ? `<button class="secondary-button" data-action="open-skins" data-id="${escapeHtml(card.card_id)}">ظاهر کارت</button>` : ""}
        ${card.origin !== 'custom' && state.profile?.progression_v2_enabled && forms.length ? `<section class="card-sale-section"><h3>فروش نسخه‌ها</h3><div class="card-sale-actions">${forms.map(rarity => `<button class="secondary-button" data-action="preview-sell" data-value="${rarity}" ${state.loading ? 'disabled' : ''}>فروش یک ${rarityNames[rarity]}</button>`).join("")}</div></section>` : ""}${state.pendingSale?.cardId === card.card_id ? `<div class="upgrade-confirm card-sale-confirm" role="alertdialog" aria-label="تأیید فروش کارت"><strong>فروش یک ${rarityNames[state.pendingSale.rarity as keyof typeof rarityNames]} از ${escapeHtml(card.display_name || card.name)}</strong><p>${state.pendingSale.price.toLocaleString('fa-IR')} سکه به موجودی‌ات اضافه می‌شود.</p>${Object.values(counts).reduce((sum,count) => sum+count,0) === 1 ? '<p>این آخرین نسخهٔ این شخصیت است؛ دک‌های دارای آن نامعتبر می‌شوند.</p>' : ''}<div><button class="secondary-button" data-action="cancel-sell" ${state.loading ? 'disabled' : ''}>نه، منصرف شدم</button><button class="primary-button" data-action="confirm-sell" ${state.loading ? 'disabled' : ''}>بله، بفروش</button></div></div>` : ""}
        </section>` : state.cardDetailSection === 'forms' ? `<section class="card-detail-panel" aria-label="انتخاب فرم فعال"><h3>با کدام فرم بازی می‌کنی؟</h3><p>یکی از فرم‌های موجودت را فعال کن. نسخه‌ای مصرف نمی‌شود و می‌توانی دوباره تغییرش بدهی.</p><div class="card-form-list">${formControls || '<p>این کارت فقط یک فرم دارد.</p>'}</div></section>` : `<section class="card-detail-panel" aria-label="ارتقای کارت"><h3>ساخت فرم بالاتر</h3><p>نسخه‌های تکراری همین شخصیت را برای ارتقا مصرف می‌کنی. پیش از تأیید، هزینه و نتیجه را می‌بینی.</p><div class="card-upgrade-list">${copyFusionControls || (state.profile?.progression_v2_enabled ? '<p>نسخهٔ نورمال یا اپیک برای ارتقا نداری.</p>' : '')}</div>${upgradeControl}
        ${pendingCopies ? `<div class="upgrade-confirm" role="alertdialog" aria-label="تأیید ترکیب نسخه‌ها"><strong>نسخه‌ها را مصرف کنیم؟</strong><p>${pendingCopies.preview?.required ?? 3} ${pendingCopies.target === "epic" ? "Normal" : "Epic"} همین شخصیت → ۱ ${pendingCopies.target.toUpperCase()}؛ ${pendingCopies.preview?.xp ?? (pendingCopies.target === "epic" ? 15 : 30)} XP${pendingCopies.preview ? ` · ${pendingCopies.preview.upgrade_cards_required} کارت ارتقا` : ""}</p><div><button class="secondary-button" data-action="cancel-copy-fusion">انصراف</button><button class="primary-button" data-action="confirm-copy-fusion" ${state.loading ? "disabled" : ""}>تأیید و مصرف نسخه‌ها</button></div></div>` : ""}
        ${confirm}</section>`}
      </div>
    </aside>`;
}

function decksTemplate(): string {
  const decks = state.decks.map((deck) => `<article class="deck-panel glass-panel">
    <header><div><small>${deck.is_valid ? "آماده نبرد" : escapeHtml(deck.invalid_reason || "نیازمند اصلاح")}</small><h2>${escapeHtml(deck.deck_name)}</h2></div><strong>+${deck.synergy.score}</strong></header>
    <div class="deck-card-strip">${deck.cards.map((card) => `<span title="${escapeHtml(card.display_name || card.name)}" style="background-image:url('${escapeHtml(card.image_url)}')"><b dir="auto">${escapeHtml(card.display_name || card.name)}</b></span>`).join("")}</div>
    <p>${deck.synergy.reasons.length ? deck.synergy.reasons.map(escapeHtml).join(" · ") : "بدون هم‌افزایی ویژه"}</p>
    <footer><button class="secondary-button" data-action="edit-deck" data-id="${escapeHtml(deck.deck_id)}">ویرایش</button><button class="danger-button" data-action="ask-delete-deck" data-id="${escapeHtml(deck.deck_id)}">حذف</button></footer>
  </article>`).join("");
  return `<section class="screen hub-screen decks-screen">
    ${resourceHud()}
    <div class="hub-scroll">
      <header class="hub-title"><div><p class="eyebrow">DECK LAB</p><h1>دک‌های من</h1></div><button class="compact-cta" data-action="new-deck">دک جدید</button></header>
      <p class="section-note">چهار کارت انتخاب کن؛ ترکیبی بساز که نقطه‌ضعف‌های هم را پوشش بدهند.</p>
      <div class="deck-list">${state.loading ? skeletons() : decks || `<div class="empty-deck"><div class="empty-deck__cards" aria-hidden="true"><i></i><i>${lobbyIcon("decks")}</i><i></i></div><h2>ترکیب برنده‌ات را بساز</h2><p>هنوز دکی نساختی.</p><button class="secondary-button" data-action="new-deck">ساخت اولین دک</button></div>`}</div>
    </div>
    ${bottomNav("decks")}
    ${state.deckEditor ? deckEditorSheet() : ""}
    ${state.deleteDeckId ? deleteDeckConfirm() : ""}
  </section>`;
}

function deckEditorSheet(): string {
  const editor = state.deckEditor!;
  return `<div class="sheet-backdrop" data-action="close-deck-editor"></div><aside class="deck-editor glass-panel" role="dialog" aria-modal="true" aria-label="ویرایش دک">
    <header><div><p class="eyebrow">${editor.deckId ? "EDIT DECK" : "NEW DECK"}</p><h2>${editor.deckId ? "ویرایش دک" : "ساخت دک"}</h2></div><button class="sheet-close" data-action="close-deck-editor" aria-label="بستن">×</button></header>
    <label class="deck-name-field"><span>نام دک</span><input id="deck-name" maxlength="20" value="${escapeHtml(editor.name)}" placeholder="مثلاً تیم اصلی"></label>
    <div class="selection-counter"><strong>${editor.cardIds.length} / 4</strong><span>چهار کارت متفاوت انتخاب کن</span></div>
    <div class="deck-picker">${state.cards.filter(card=>card.origin!=="custom").map((card) => `<button class="deck-pick ${editor.cardIds.includes(card.card_id) ? "is-selected" : ""}" data-action="toggle-deck-card" data-id="${escapeHtml(card.card_id)}" aria-pressed="${editor.cardIds.includes(card.card_id)}"><span style="background-image:url('${escapeHtml(card.image_url)}')"></span><b dir="auto">${escapeHtml(card.display_name || card.name)}</b><small dir="ltr">${escapeHtml(card.rarity.toUpperCase())}</small></button>`).join("")}</div>
    <button class="primary-button" data-action="save-deck" ${editor.cardIds.length !== 4 || state.loading ? "disabled" : ""}>${state.loading ? "در حال ذخیره…" : "ذخیره دک"}</button>
  </aside>`;
}

function deleteDeckConfirm(): string {
  const deck = state.decks.find((item) => item.deck_id === state.deleteDeckId);
  return `<div class="sheet-backdrop" data-action="cancel-delete-deck"></div><aside class="confirm-dialog glass-panel" role="alertdialog" aria-modal="true" aria-label="تأیید حذف دک"><h2>حذف «${escapeHtml(deck?.deck_name || "دک") }»؟</h2><p>کارت‌ها حذف نمی‌شوند؛ فقط ترکیب دک پاک می‌شود.</p><div><button class="secondary-button" data-action="cancel-delete-deck">انصراف</button><button class="danger-button" data-action="confirm-delete-deck" ${state.loading ? "disabled" : ""}>حذف دک</button></div></aside>`;
}

function rewardReveal(card?: CardData, ability?: { title: string }, title = 'این کارت را گرفتی'): string {
  return card ? `<article class="reward-reveal glass-panel" aria-label="کارت دریافتی" aria-live="polite"><span style="background-image:url('${escapeHtml(card.image_url)}')" role="img" aria-label="${escapeHtml(card.display_name || card.name)}"></span><div><small>${escapeHtml(title)}</small><h2 dir="auto">${escapeHtml(card.display_name || card.name)}</h2><b dir="ltr">${escapeHtml(card.rarity.toUpperCase())}</b>${ability ? `<p>🎁 ابیلیتی مصرفی: ${escapeHtml(ability.title)} ×۱</p>` : ""}</div></article>` : "";
}

function progressTemplate(): string {
  const claim = state.claimStatus;
  const v2 = state.profile?.progression_v2_enabled;
  const ticketChance = state.profile?.economy?.daily_ticket_percent ?? 20;
  const claimTitle = v2 ? "پاداش روزانه" : "کارت روزانه";
  const claimDescription = v2 ? `${100 - ticketChance}٪ کارت Normal یا ${ticketChance}٪ Silver Ticket؛ همراه یک ابیلیتی مصرفی.` : `${claim?.pool_count ?? 0} کارت در Pool؛ نسخهٔ تکراری هم به موجودی اضافه می‌شود.`;
  const missions = state.missions.map((mission) => `<article class="mission-card glass-panel ${mission.completed ? "is-complete" : ""}">
    <header><div><small dir="auto">${escapeHtml(mission.card_name)}</small><h2>${escapeHtml(mission.name)}</h2></div><strong>${mission.progress_percent}%</strong></header>
    <p>${escapeHtml(mission.description)}</p><i><b style="width:${mission.progress_percent}%"></b></i>
    ${mission.reward_text ? `<p>🎁 ${escapeHtml(mission.reward_text)}</p>` : state.profile?.progression_v2_enabled ? `<p>پاداش: ${mission.xp_reward ?? 0} XP · ${mission.coin_reward ?? 0} سکه</p>` : ""}
    ${mission.expires_at ? `<p>⏳ پایان: ${escapeHtml(new Date(mission.expires_at).toLocaleString('fa-IR',{timeZone:'Asia/Tehran'}))}</p>` : ""}
    ${mission.goals?.length ? `<p>${mission.goals.map((g,i)=>`هدف ${i+1}: ${g.current} / ${g.target} ${escapeHtml(g.label || "")}`).join(' · ')}</p>` : ""}
    <footer><span dir="ltr">${mission.current_progress} / ${mission.target}</span>${mission.reward_claimed ? '<em>دریافت شده</em>' : mission.can_claim ? `<button data-action="claim-mission" data-id="${escapeHtml(mission.mission_id)}">${state.profile?.progression_v2_enabled ? "دریافت پاداش" : "دریافت Legend"}</button>` : '<em>در حال انجام</em>'}</footer>
  </article>`).join("");
  return `<section class="screen hub-screen progress-screen">
    ${resourceHud()}<div class="hub-scroll"><header class="hub-title"><div><p class="eyebrow">PROGRESS</p><h1>پیشرفت و پاداش</h1></div></header>
    ${playerProgress(state.profile)}
    <button class="secondary-button" data-action="open-achievements">🏅 اچیومنت‌ها و مدال‌ها</button>
    <article class="daily-claim glass-panel"><div><small>${v2 ? "DAILY REWARD" : "DAILY CARD"}</small><h2>${claim?.pool_exhausted ? "کارت Normal موجود نیست" : claim?.can_claim ? `${claimTitle} آماده است` : "پاداش امروز دریافت شده"}</h2><p>${claim?.pool_exhausted ? "فعلاً کاتالوگ کارت Normal ندارد؛ نوبت Claim مصرف نشده است." : claim?.can_claim ? claimDescription : `دریافت بعدی: ${formatDuration(claim?.remaining_seconds)}`}</p></div><button data-action="claim-daily" ${!claim?.can_claim || state.loading ? "disabled" : ""}>${state.loading ? "…" : v2 ? "دریافت پاداش" : "دریافت کارت"}</button></article>
    ${rewardReveal(state.rewardCard, state.rewardAbility)}
    ${state.missionReward ? `<article class="mission-card glass-panel" role="status">${state.missionRewardArt ? `<img src="/api/v1/missions/reward-art/${escapeHtml(state.missionRewardArt)}" alt="جایزهٔ ذخیره‌شده" style="width:140px;max-width:100%">` : ''}<p style="white-space:pre-wrap">${escapeHtml(state.missionReward)}</p></article>` : ''}
    ${state.rewardTicket ? `<article class="mission-card glass-panel"><h2>🎟 یک Silver Ticket دریافت شد</h2><p>ابیلیتی مصرفی: ${escapeHtml(state.rewardAbility?.title)} ×۱</p></article>` : ""}
    <header class="subsection-title"><h2>${state.profile?.progression_v2_enabled ? "مأموریت‌ها" : "مأموریت‌های کارت"}</h2><span>${state.missions.length}</span></header><div class="mission-list">${state.loading ? skeletons() : missions || '<p class="empty-state">برای کارت‌های فعلی مأموریتی ثبت نشده است.</p>'}</div></div>${bottomNav("progress")}
  </section>`;
}

function skinsSheet(): string {
  const panel = state.skinPanel!;
  const card = state.cards.find((item) => item.card_id === panel.cardId);
  const items = panel.data.skins.map((skin) => {
    const unlocked = Boolean(skin.unlocked);
    const active = panel.data.active_skin_id === skin.skin_id;
    return `<article class="skin-card ${active ? "is-active" : ""}"><span style="background-image:url('${escapeHtml(skin.image_url)}')"></span><div><small dir="ltr">${escapeHtml(skin.skin_type.toUpperCase())}</small><h3 dir="auto">${escapeHtml(skin.name)}</h3><p>${escapeHtml(skin.description || "ظاهر اختصاصی کارت")}</p></div>${active ? '<b>فعال</b>' : unlocked ? `<button data-action="activate-skin" data-card="${escapeHtml(panel.cardId)}" data-id="${escapeHtml(skin.skin_id)}">فعال‌کردن</button>` : `<button data-action="purchase-skin" data-card="${escapeHtml(panel.cardId)}" data-id="${escapeHtml(skin.skin_id)}">${skin.price.toLocaleString("fa-IR")} سکه</button>`}</article>`;
  }).join("");
  return `<div class="sheet-backdrop" data-action="close-skins"></div><aside class="skins-sheet glass-panel" role="dialog" aria-modal="true" aria-label="پوسته‌های کارت"><header><div><p class="eyebrow">CARD SKINS</p><h2 dir="auto">${escapeHtml(card?.name || "ظاهر کارت")}</h2></div><button class="sheet-close" data-action="close-skins" aria-label="بستن">×</button></header><button class="default-skin ${panel.data.active_skin_id ? "" : "is-active"}" data-action="activate-default-skin" data-card="${escapeHtml(panel.cardId)}">ظاهر پیش‌فرض ${panel.data.active_skin_id ? "" : "· فعال"}</button><div class="skin-list">${items || '<p class="empty-state">هنوز پوسته‌ای برای این کارت ثبت نشده است.</p>'}</div></aside>`;
}

function avatarShopLinks(): string {
  return `<div class="avatar-shop-links"><button class="secondary-button" data-action="avatar-shop">آواتار و پس‌زمینه</button></div>`;
}

function arenaGalleryTemplate(): string {
  const arena = state.arenaDetail;
  if (arena) {
    const modes:Record<string,string> = {quick:'کوییک',deck:'دک',three_round:'سه‌راندی',mini_three_round:'سه‌راندی'};
    const rules = Object.entries(arena.rules).map(([mode,lines]) =>
      `<h3>${escapeHtml(modes[mode] || mode)}</h3><ul>${lines.map(line=>`<li>${escapeHtml(line)}</li>`).join('')}</ul>`).join('');
    return `<article class="arena-detail glass-panel">
      <button data-action="arena-list">← زمین‌های من</button>
      <h2>${escapeHtml(arena.title)}</h2>
      ${arena.fullImage ? `<img src="${escapeHtml(arena.fullImage)}" alt="${escapeHtml(arena.title)}">` : '<p>تصویر زمین در دسترس نیست.</p>'}
      <p>${arena.games.toLocaleString('fa-IR')} بازی · ${arena.wins.toLocaleString('fa-IR')} برد</p>
      <p class="arena-description">${escapeHtml(arena.description)}</p>
      ${rules}
      <button class="avatar-save" data-action="arena-use">انتخاب برای پروفایل</button>
    </article>`;
  }
  if (!state.arenaGallery) return '<p>در حال دریافت زمین‌ها…</p>';
  if (!state.arenaGallery.length) return '<p>با تکمیل اولین نبرد روی هر زمین، اون زمین اینجا باز می‌شه.</p>';
  return state.arenaGallery.map((item, index) => `<button class="avatar-option arena-option" data-action="arena-detail" data-index="${index}">
    ${item.image_url ? `<img src="${escapeHtml(item.image_url)}" alt="">` : ''}
    <strong>${escapeHtml(item.title)}</strong>
    <span>${item.games.toLocaleString('fa-IR')} بازی · ${item.wins.toLocaleString('fa-IR')} برد</span>
  </button>`).join('');
}

async function loadArenaGallery(): Promise<void> {
  state.arenaDetail=undefined;
  state.arenaGallery=undefined;
  state.avatarTab='arenas';
  render();
  try {
    const result = await api.arenaGallery(()=>{if(state.screen==='avatars' && state.avatarTab==='arenas')render();});
    state.arenaGallery=result.arenas;
  } catch {
    state.avatarTab='background';
    showToast('دریافت زمین‌ها انجام نشد');
  }
  render();
}

async function showArenaDetail(index: number): Promise<void> {
  const arena=state.arenaGallery?.[index];
  if(!arena)return;
  arena.fullImage=await api.arenaImage(arena.full_url);
  if(state.screen!=='avatars' || state.avatarTab!=='arenas')return;
  state.arenaDetail=arena;
  render();
  ui.querySelector('.arena-detail')?.scrollIntoView({block:'start'});
}

function avatarsTemplate(): string {
  const catalog = state.avatars, draft = state.avatarDraft;
  if (!catalog || !draft) return `<section class="screen hub-screen"><div class="hub-scroll"><h1>ظاهر آواتار</h1><p>${state.loading ? 'در حال دریافت…' : 'دریافت اطلاعات آواتار انجام نشد.'}</p><button data-action="retry-avatars" ${state.loading ? 'disabled' : ''}>تلاش دوباره</button></div></section>`;
  const inherited = draft.slot !== 'profile' && draft.inherit_profile;
  const preview = inherited ? catalog.selections.profile : draft;
  const available = draft.frame.owned && draft.background.owned;
  const option = (item: AvatarItem) => {
    const combination = {...preview,[item.kind]:item};
    const selected = preview[item.kind].item_id === item.item_id;
    return `<article class="avatar-option ${selected ? 'is-active' : ''}">${item.ready ? avatarLayers(combination) : '<p>تصویر در حال آماده‌سازی</p>'}<h3>${escapeHtml(item.title)}</h3><p>${item.owned ? item.free ? 'رایگان' : 'در اختیار داری' : item.access_mode==='reward' ? 'ویژهٔ مأموریت و اچیومنت' : `${item.price.toLocaleString('fa-IR')} سکه`}</p><button data-action="avatar-try" data-id="${escapeHtml(item.item_id)}" ${!item.ready || inherited ? 'disabled' : ''}>${item.owned ? 'انتخاب' : 'امتحان روی آواتار من'}</button>${!item.owned && item.for_sale && item.ready ? `<button data-action="v2-quote" data-value="avatar:${escapeHtml(item.item_id)}" ${state.loading || !state.profile?.progression_v2_enabled ? 'disabled' : ''}>خرید</button>` : ''}</article>`;
  };
  const options = state.avatarTab === 'arenas' ? arenaGalleryTemplate() : state.avatarTab === 'face'
    ? catalog.faces.map((face, index) => {
      const activeFace = preview.face;
      const selected = Boolean(activeFace.uses_default) === Boolean(face.uses_default)
        && activeFace.card_id === face.card_id && activeFace.rarity === face.rarity
        && (activeFace.free_face_id || null) === (face.free_face_id || null);
      return `<article class="avatar-option ${selected ? 'is-active' : ''}">
        ${avatarLayers({...preview, face})}<h3>${escapeHtml(face.name)}</h3>
        <button data-action="avatar-face" data-index="${index}" ${inherited ? 'disabled' : ''}>انتخاب</button>
      </article>`;
    }).join('') + (catalog.face_offers || []).map(face=>faceOfferTemplate(face,preview)).join('')
    : catalog.items.filter(item => item.kind === state.avatarTab).map(option).join('');
  const quote = state.shopQuote ? `<div class="upgrade-confirm" role="alertdialog" aria-label="تأیید خرید آیتم آواتار"><strong>${escapeHtml(catalog.items.find(item => 'avatar:'+item.item_id === state.shopQuoteItem)?.title || catalog.face_offers?.find(face => 'avatar:'+face.item_id===state.shopQuoteItem)?.name || 'آیتم انتخابی')}: ${state.shopQuote.price.toLocaleString('fa-IR')} سکه</strong><p>خرید دائمی است؛ ظاهر انتخاب‌شده با دکمهٔ ذخیره فعال می‌شود.</p><button data-action="v2-buy" ${state.loading ? 'disabled' : ''}>تأیید خرید</button><button data-action="v2-cancel">انصراف</button></div>` : '';
  return `<section class="screen hub-screen avatar-screen">${resourceHud()}<div class="hub-scroll"><header class="hub-title"><h1>${state.avatarShop ? 'فروشگاه آواتار' : 'ظاهر آواتار'}</h1></header><div class="avatar-toolbar"><label>نمایش در <select id="avatar-slot">${(['profile','easy','deck'] as const).map(slot => `<option value="${slot}" ${slot === draft.slot ? 'selected' : ''}>${{profile:'پروفایل',easy:'برد ایزی',deck:'برد دک'}[slot]}</option>`).join('')}</select></label><span>${(state.profile?.coins || 0).toLocaleString('fa-IR')} سکه</span></div>${draft.slot !== 'profile' ? `<label class="avatar-inherit"><input id="avatar-inherit" type="checkbox" ${draft.inherit_profile ? 'checked' : ''}>استفاده از آواتار پروفایل</label>` : ''}<div class="avatar-preview">${avatarLayers(preview)}</div><p class="avatar-note">${preview.face.kind === 'legacy' ? 'این تصویر قدیمی قاب دارد؛ پس از جایگزینی با سر شفاف، قاب و پس‌زمینهٔ انتخابی روی آن نمایش داده می‌شوند.' : 'چهره‌های رایگان برای همه‌اند؛ چهرهٔ شخصیت با داشتن Legend یا Rare آزاد می‌شود.'}</p>${quote}<div class="avatar-tabs">${(['face','frame','background','arenas'] as const).map(tab => `<button class="secondary-button ${state.avatarTab === tab ? 'is-active' : ''}" data-action="avatar-tab" data-value="${tab}">${{face:'چهره',frame:'قاب',background:'پس‌زمینه',arenas:'زمین‌های من'}[tab]}</button>`).join('')}</div><div class="avatar-options">${options}</div><button class="avatar-save" data-action="avatar-save" ${state.loading || (!inherited && !available) ? 'disabled' : ''}>${!inherited && !available ? 'برای ذخیره، آیتم آزمایشی را بخر یا عوض کن' : 'ذخیرهٔ آواتار'}</button><p class="avatar-note">شعار برد ایزی و دک از همان تنظیمات قبلی خودت خوانده می‌شود.</p></div>${bottomNav(state.avatarShop ? 'shop' : undefined)}</section>`;
}

async function openAvatars(shop = false, tab: typeof state.avatarTab = 'face'): Promise<void> {
  if (state.loading) return;
  state.screen = 'avatars'; state.avatarShop = shop; state.avatarTab = tab;
  state.arenaDetail=undefined;
  state.arenaGallery=undefined;
  state.shopQuote = undefined; state.shopQuoteItem = undefined;
  state.loading = true; render();
  try {
    state.avatars = await api.avatars(() => { if (state.screen === 'avatars') render(); });
    state.avatarDraft = {...state.avatars.selections.profile};
  }
  catch (error) { showToast(error instanceof Error ? error.message : 'آواتارها دریافت نشدند'); }
  finally { state.loading = false; render(); }
}

async function saveAvatar(): Promise<void> {
  if (state.loading || !state.avatarDraft) return;
  state.loading = true; render();
  try {
    const draft = state.avatarDraft.inherit_profile ? {...state.avatars!.selections.profile,slot:state.avatarDraft.slot,inherit_profile:true} : state.avatarDraft;
    state.avatars = await api.saveAvatar(draft); state.avatarDraft = {...state.avatars.selections[draft.slot]};
    await refreshProfile(); showToast('آواتار ذخیره شد', 'success'); haptic('success');
  } catch (error) { showToast(error instanceof Error ? error.message : 'ذخیره انجام نشد'); }
  finally { state.loading = false; render(); }
}

function shopOrderLinks(): string {
  const data=state.shopCatalog;
  if(!data)return '<p class="section-note">اطلاعات سفارش‌ها دریافت نشده است.</p><button class="secondary-button" data-action="hub-shop">دریافت دوبارهٔ فروشگاه</button>';
  return `<div class="shop-order-links">${(['coins','custom'] as Array<'coins'|'custom'>).sort((a,b)=>data[a].order-data[b].order).filter(key=>data[key].enabled).map(key=>`<button class="secondary-button" data-action="shop-order" data-value="${key}">${escapeHtml(data[key].title)}</button>`).join('')}</div>`;
}

function shopOrderText(value:string): string {
  // Escape authored text first; only HTTPS links and Telegram usernames become links.
  const matches=value.matchAll(/https:\/\/[^\s<>"']+|@[A-Za-z][A-Za-z0-9_]{3,31}/g);
  let html='',index=0;
  for(const match of matches){const start=match.index!;html+=escapeHtml(value.slice(index,start));const url=match[0].startsWith('@')?'https://t.me/'+match[0].slice(1):match[0];html+=`<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(match[0])}</a>`;index=start+match[0].length;}
  return html+escapeHtml(value.slice(index));
}

function shopOrderTemplate(): string {
  const data=state.shopCatalog!,key=state.shopSection!,page=data[key];
  let content='';
  if(!page.enabled)content='<p>این بخش فعلاً فعال نیست.</p>';
  else if(key==='custom')content=`${data.custom.has_image?`<img class="shop-custom-image" src="/api/v1/shop/image?v=${data.revision}" alt="سفارش کارت سفارشی">`:''}<div class="shop-authored-text">${shopOrderText(page.text)}</div>`;
  else {
    const packages=data.coins.packages,selected=packages.find(p=>p.id===state.selectedCoinPackage);
    if(state.selectedCoinPackage==='custom')content=`<div class="shop-authored-text">${shopOrderText(data.coins.custom_text)}</div>`;
    else if(selected)content=`<article class="glass-panel shop-package-detail"><h2>${escapeHtml(selected.title)}</h2><p>🪙 ${selected.coins.toLocaleString('fa-IR')} سکه · ${selected.price_toman.toLocaleString('fa-IR')} تومان</p><div class="shop-authored-text">${shopOrderText(selected.description)}</div></article><div class="shop-authored-text">${shopOrderText(page.text)}</div>`;
    else content=`<div class="shop-authored-text">${shopOrderText(page.text)}</div><div class="shop-items">${packages.map(p=>`<article class="shop-item glass-panel"><div><h2>${escapeHtml(p.title)}</h2><p>🪙 ${p.coins.toLocaleString('fa-IR')} سکه · ${p.price_toman.toLocaleString('fa-IR')} تومان</p><p>${escapeHtml(p.description)}</p></div><button data-action="shop-package" data-value="${escapeHtml(p.id)}">اطلاعات خرید</button></article>`).join('')}</div>`;
    content+=`<button class="secondary-button" data-action="shop-package" data-value="custom">تعداد دلخواه</button>${state.selectedCoinPackage?'<button class="secondary-button" data-action="shop-package" data-value="">بسته‌های سکه</button>':''}`;
  }
  return `<section class="screen hub-screen shop-screen">${resourceHud()}<div class="hub-scroll"><header class="hub-title"><h1>${escapeHtml(page.title)}</h1></header>${content}<button class="secondary-button" data-action="shop-items">بازگشت به فروشگاه</button></div>${bottomNav('shop')}</section>`;
}

function economyShopTemplate(): string {
  const economy = state.profile?.economy;
  const labels: Record<string, string> = { upgrade_card: 'کارت ارتقا', silver_ticket: 'Silver Ticket', deck_slot: 'ظرفیت دک', refill: 'پرکردن قلب‌ها', permanent_heart: 'قلب دائمی' };
  const descriptions: Record<string, string> = { upgrade_card: "برای ارتقای کارت‌های واجد شرایط", silver_ticket: "برای دریافت Silver Claim", deck_slot: "افزایش ظرفیت دک", refill: "جان‌های خالی را پر می‌کند", permanent_heart: "حداکثر جان را یک واحد بیشتر می‌کند" };
  const products=state.shopCatalog?.items.filter(p=>!p.key.startsWith('ability:')) || Object.entries(economy?.shop || {}).map(([key,rule])=>({key,title:labels[key]||key,description:descriptions[key]||'',...rule}));
  const items = products.filter(p=>p.enabled).map(p=>`<article class="shop-item glass-panel">${shopArt(p.key)}<div><h2>${escapeHtml(p.title)}</h2><p>${escapeHtml(p.description)}</p></div><button data-action="v2-quote" data-value="${escapeHtml(p.key)}">دیدن قیمت</button></article>`).join('');
  const selectedTitle = state.shopCatalog?.items.find(p=>p.key===state.shopQuoteItem)?.title || state.abilityShop?.find(item => 'ability:'+item.key === state.shopQuoteItem)?.title || labels[state.shopQuoteItem || ''] || 'آیتم انتخابی';
  const quote = state.shopQuote ? `<div class="upgrade-confirm" role="alertdialog" aria-label="تأیید خرید"><strong>${escapeHtml(selectedTitle)}: ${state.shopQuote.price.toLocaleString('fa-IR')} سکه</strong><p>پس از تأیید از موجودی برداشت می‌شود.</p><button data-action="v2-buy" ${state.loading ? 'disabled' : ''}>تأیید خرید</button><button data-action="v2-cancel" ${state.loading ? 'disabled' : ''}>انصراف</button></div>` : '';
  const abilities = `<section class="ability-shop" aria-label="ابیلیتی کارت‌ها"><h2>ابیلیتی کارت‌ها</h2><p class="section-note">برای استفاده در مبارزه؛ هر خرید یک عدد به موجودی‌ات اضافه می‌کند.</p>${state.abilityShopError || (!state.abilityShop && !state.loading) ? '<p>دریافت ابیلیتی‌ها انجام نشد.</p><button class="secondary-button" data-action="hub-shop">تلاش دوباره</button>' : state.abilityShop ? `<div class="shop-items">${state.abilityShop.map(item => `<article class="shop-item ability-shop-item glass-panel" data-ability="${escapeHtml(item.key)}"><div><h2>${escapeHtml(item.title)}</h2><p>${escapeHtml(item.description)}</p><p class="ability-stock">موجودی: ${item.quantity.toLocaleString('fa-IR')}</p><p>${item.price.toLocaleString('fa-IR')} سکه</p></div><button data-action="v2-quote" data-value="ability:${escapeHtml(item.key)}" ${state.loading || !item.enabled || (state.profile?.coins ?? 0) < item.price ? 'disabled' : ''}>${!item.enabled ? 'ناموجود' : (state.profile?.coins ?? 0) < item.price ? 'سکه کافی نداری' : 'خرید'}</button></article>`).join('')}</div>` : '<p>در حال دریافت ابیلیتی‌ها…</p>'}</section>`;
  return `<section class="screen hub-screen shop-screen">${resourceHud()}<div class="hub-scroll"><header class="hub-title"><div><p class="eyebrow">SHOP</p><h1>فروشگاه</h1></div></header><div class="shop-inventory glass-panel"><span>🎟 ${economy?.items.silver_ticket ?? 0} بلیت</span><span>✦ ${economy?.items.upgrade_card ?? 0} کارت ارتقا</span><span>▣ ${economy?.capacity.slots ?? 3} ظرفیت دک</span></div><article class="shop-item shop-item--featured glass-panel">${shopArt("silver_ticket")}<div><h2>Silver Claim</h2><p>${economy?.items.free_silver_claim ?? 0} دریافت رایگان؛ پس از آن با ${economy?.silver_claim_tickets ?? 3} بلیت.</p></div><button data-action="v2-silver" ${state.loading ? 'disabled' : ''}>دریافت Epic</button></article>${rewardReveal(state.silverRewardCard)}${shopOrderLinks()}${quote}<div class="shop-items">${items}</div>${abilities}<p class="section-note">ارتقا و فروش کارت از بخش جزئیات همان کارت انجام می‌شود.</p><button class="secondary-button" data-action="open-collection">دیدن کارت‌ها</button></div>${bottomNav('shop')}</section>`;
}

async function askCopyFusion(target: 'epic' | 'legend'): Promise<void> {
  if (!state.detailCard || state.loading) return;
  const cardId = state.detailCard.card_id;
  if (!state.profile?.progression_v2_enabled) { state.pendingCopyFusion = { cardId, target }; render(); ui.querySelector('.card-detail-panel .upgrade-confirm')?.scrollIntoView({ block: 'nearest' }); return; }
  state.loading = true; render();
  try {
    const preview = await api.copyPreview(cardId, target);
    if (!preview.ok) throw new Error(preview.error || 'نسخه یا کارت ارتقا کافی نیست؛ دستور Legend باید در تنظیمات ادمین ثبت شود.');
    state.pendingCopyFusion = { cardId, target, preview, requestKey: crypto.randomUUID() };
  } catch (error) { showToast(error instanceof Error ? error.message : 'پیش‌نمایش دریافت نشد'); }
  finally { state.loading = false; render(); ui.querySelector('.card-detail-panel .upgrade-confirm')?.scrollIntoView({ block: 'nearest' }); }
}

async function quoteEconomy(item: string): Promise<void> {
  state.shopQuote = undefined; state.shopQuoteItem = undefined;
  state.loading = true; render();
  try { state.shopQuote = await api.economyQuote(item); state.shopQuoteItem = item; }
  catch (error) { showToast(error instanceof Error ? error.message : 'قیمت دریافت نشد'); }
  finally {
    state.loading = false; render();
    if (['avatars', 'shop'].includes(state.screen) && state.shopQuote) ui.querySelector('[role="alertdialog"]')?.scrollIntoView({block:'center'});
  }
}

async function purchaseEconomy(): Promise<void> {
  if (!state.shopQuote || state.loading) return;
  const item = state.shopQuoteItem;
  state.loading = true; render();
  try {
    const result = await api.economyPurchase(state.shopQuote.quote_id); state.profile = result.profile;
    if (result.abilities) state.abilityShop = result.abilities;
    state.shopQuote = undefined; state.shopQuoteItem = undefined;
    if (item?.startsWith('avatar:')) {
      state.avatars = await api.avatars();
      if (state.avatarDraft) for (const kind of ['frame','background'] as const) {
        state.avatarDraft[kind] = state.avatars.items.find(next => next.item_id === state.avatarDraft![kind].item_id) || state.avatars.selections.profile[kind];
      }
    }
    haptic("success"); showEffect(item === "refill" || item === "permanent_heart" ? "heart" : "reward"); showToast('خرید انجام شد', "success");
  }
  catch (error) { showToast(error instanceof Error ? error.message : 'خرید انجام نشد'); }
  finally { state.loading = false; render(); }
}

async function silverClaim(): Promise<void> {
  if (state.loading) return;
  state.silverRewardCard = undefined;
  state.loading = true; state.silverRequestKey ||= crypto.randomUUID(); render();
  try {
    const result = await api.silverClaim(state.silverRequestKey);
    state.profile = result.profile;
    state.silverRequestKey = undefined;
    state.silverRewardCard = result.card || undefined;
    haptic("success"); showEffect("reward");
    showToast(result.card ? `${result.card.name} · ${result.rarity.toUpperCase()} دریافت شد` : 'کارت Epic دریافت شد', "success");
  }
  catch (error) { showToast(error instanceof Error ? error.message : 'دریافت Epic انجام نشد'); }
  finally { state.loading = false; render(); ui.querySelector('.shop-screen .reward-reveal')?.scrollIntoView({ block: 'center', behavior: 'smooth' }); }
}

async function previewSale(rarity: string): Promise<void> {
  if (!state.detailCard || state.loading) return;
  const cardId = state.detailCard.card_id;
  state.pendingSale = undefined; state.saleReceipt = undefined;
  state.loading = true; render();
  try { const preview = await api.sellPreview(cardId, rarity); if (state.detailCard?.card_id === cardId) state.pendingSale = { cardId, rarity, requestKey: crypto.randomUUID(), ...preview }; }
  catch (error) { showToast(error instanceof Error ? error.message : 'فروش در دسترس نیست'); }
  finally { state.loading = false; render(); ui.querySelector('.card-sale-confirm')?.scrollIntoView({ block: 'center' }); }
}

async function confirmSale(): Promise<void> {
  if (!state.pendingSale || state.detailCard?.card_id !== state.pendingSale.cardId || state.loading) return;
  const sale = state.pendingSale; state.loading = true; render();
  try {
    const result = await api.sellCard(sale.cardId, sale.rarity, sale.requestKey, sale.config_version);
    state.profile = result.profile; state.pendingSale = undefined; state.detailCard = undefined;
    state.saleReceipt = `✅ کارت با موفقیت فروخته شد؛ ${result.coins.toLocaleString('fa-IR')} سکه به موجودی‌ات اضافه شد.`;
    await loadCollection(state.collectionPage); haptic('success'); showToast(state.saleReceipt, 'success');
  }
  catch (error) {
    if (error instanceof ApiError && ['price_changed','insufficient_copies','card_ineligible'].includes(error.code || '')) state.pendingSale = undefined;
    showToast(error instanceof Error ? error.message : 'فروش انجام نشد');
  }
  finally { state.loading = false; render(); ui.querySelector('.collection-sale-receipt')?.scrollIntoView({ block: 'center' }); }
}

function shopTemplate(): string {
  if(state.shopSection&&state.shopCatalog)return shopOrderTemplate();
  if (state.profile?.progression_v2_enabled) return economyShopTemplate();
  const source = state.fusion.target === "epic" ? "normal" : "epic";
  const eligible = state.cards.filter((card) => card.origin!=="custom" && card.rarity === source);
  const selectedCards = state.fusion.cardIds.map((id) => state.cards.find((card) => card.card_id === id)).filter(Boolean) as CardData[];
  const cards = eligible.map((card) => `<button class="fusion-card ${state.fusion.cardIds.includes(card.card_id) ? "is-selected" : ""}" data-action="toggle-fusion-card" data-id="${escapeHtml(card.card_id)}" aria-pressed="${state.fusion.cardIds.includes(card.card_id)}"><span style="background-image:url('${escapeHtml(card.image_url)}')"></span><b dir="auto">${escapeHtml(card.display_name || card.name)}</b><small dir="ltr">${escapeHtml(card.rarity.toUpperCase())}</small></button>`).join("");
  const retain = selectedCards.length === 3 ? `<div class="retained-picker"><p>کدام کارت باقی بماند و ارتقا بگیرد؟</p>${selectedCards.map((card) => `<button data-action="retain-fusion-card" data-id="${escapeHtml(card.card_id)}" class="${state.fusion.retainedId === card.card_id ? "is-selected" : ""}" dir="auto">${escapeHtml(card.display_name || card.name)}</button>`).join("")}</div>` : "";
  return `<section class="screen hub-screen shop-screen">${resourceHud()}<div class="hub-scroll"><header class="hub-title"><div><p class="eyebrow">WORKSHOP</p><h1>آزمایشگاه Fusion</h1></div></header>
    ${shopOrderLinks()}<article class="fusion-warning glass-panel"><strong>سه کارت وارد می‌شوند؛ فقط یکی باقی می‌ماند.</strong><p>دو کارت دیگر برای همیشه از کلکسیون خارج می‌شوند. قبل از اجرا نتیجه را می‌بینی.</p></article>
    <div class="fusion-target"><button data-action="fusion-target" data-value="epic" class="${state.fusion.target === "epic" ? "is-active" : ""}"><b dir="ltr">NORMAL → EPIC</b><small>${state.cards.filter((card) => card.rarity === "normal").length} کارت واجد شرایط</small></button><button data-action="fusion-target" data-value="legend" class="${state.fusion.target === "legend" ? "is-active" : ""}"><b dir="ltr">EPIC → LEGEND</b><small>${state.cards.filter((card) => card.rarity === "epic").length} کارت واجد شرایط</small></button></div>
    <div class="selection-counter"><strong>${state.fusion.cardIds.length} / 3</strong><span>کارت‌های ${source.toUpperCase()}</span></div><div class="fusion-grid">${cards || '<p class="empty-state">کارت کافی برای این Fusion نداری.</p>'}</div>${retain}
    <button class="primary-button fusion-preview-button" data-action="preview-fusion" ${state.fusion.cardIds.length !== 3 || !state.fusion.retainedId || state.loading ? "disabled" : ""}>پیش‌نمایش Fusion</button></div>${bottomNav("shop")}${state.fusion.preview ? fusionConfirmDialog() : ""}</section>`;
}

function fusionConfirmDialog(): string {
  const preview = state.fusion.preview!;
  const retained = preview.cards.find((card) => card.card_id === preview.retained_card_id);
  const consumed = preview.cards.filter((card) => preview.consumed_card_ids.includes(card.card_id));
  return `<div class="sheet-backdrop" data-action="cancel-fusion"></div><aside class="fusion-confirm glass-panel" role="alertdialog" aria-modal="true" aria-label="تأیید نهایی Fusion"><p class="eyebrow">FINAL CHECK</p><h2>این عملیات قابل برگشت نیست</h2><div class="fusion-result-card"><span style="background-image:url('${escapeHtml(retained?.image_url)}')"></span><div><small>کارت باقی‌مانده</small><strong dir="auto">${escapeHtml(retained?.name)}</strong><b dir="ltr">${preview.target_rarity.toUpperCase()} · +${preview.xp} XP</b></div></div><p>کارت‌های مصرفی: ${consumed.map((card) => `<b dir="auto">${escapeHtml(card.display_name || card.name)}</b>`).join("، ")}</p><div><button class="secondary-button" data-action="cancel-fusion">بازبینی</button><button class="danger-button" data-action="execute-fusion" ${state.loading ? "disabled" : ""}>${state.loading ? "در حال Fusion…" : "تأیید و مصرف کارت‌ها"}</button></div></aside>`;
}

function cardStatStrip(card: CardData): string {
  return `<span class="card-stat-strip">${(Object.keys(labels) as StatKey[]).map((key) => `<span title="${labels[key].title}"><small aria-hidden="true">${statIcons[key]}</small><b>${card[key].toLocaleString("fa-IR")}</b></span>`).join("")}</span>`;
}

function arenaArt(url?: string | null): string {
  return url ? `<img class="arena-art" src="${safe(url)}" alt="" aria-hidden="true" decoding="async" fetchpriority="low">` : "";
}

const SHOW_QUICK_MODE_ENTRY = false;

function lobbyTemplate(): string {
  const p = state.profile;
  const featured = state.featuredCards.length ? state.featuredCards : [undefined, undefined, undefined];
  const pending = state.profileStatus === "loading" && !p;
  const value = (amount?: number) => pending ? "…" : amount === undefined ? "—" : amount.toLocaleString("fa-IR");
  const firstName = escapeHtml(p?.first_name || "بازیکن");
  const initial = escapeHtml((p?.first_name || "T").slice(0, 1));
  return `
    <section class="screen lobby-screen hub-screen">
      <header class="lobby-command-bar glass-panel">
        <button class="lobby-identity" data-action="open-profile" aria-label="نمایش پروفایل ${firstName}">
          <span class="lobby-identity__avatar">${initial}<i aria-hidden="true"></i></span>
          <span class="lobby-identity__copy"><small>فرمانده</small><strong>${firstName}</strong></span>
          <span class="lobby-identity__level" dir="ltr">LV ${p?.level ?? 1}</span>
        </button>
        <div class="lobby-resource-grid" aria-label="منابع بازیکن">
          <span class="lobby-resource lobby-resource--heart">${lobbyIcon("heart")}<span><small>جان</small><b dir="ltr">${p ? `${p.hearts}/${p.max_hearts}` : value()}</b></span></span>
          <span class="lobby-resource lobby-resource--coin">${lobbyIcon("coin")}<span><small>سکه</small><b>${value(p?.coins)}</b></span></span>
          <span class="lobby-resource lobby-resource--cards">${lobbyIcon("cards")}<span><small>کارت</small><b>${value(p?.counts?.cards)}</b></span></span>
          <span class="lobby-resource lobby-resource--decks">${lobbyIcon("decks")}<span><small>دک</small><b>${value(p?.counts?.decks)}</b></span></span>
        </div>
      </header>
      ${profileStatusNotice()}
      <div class="lobby-table">
        <header class="table-heading"><span class="table-heading__line"></span><span dir="ltr">TELBATTLE <b>ARENA</b></span><span class="table-heading__line"></span></header>
        <div class="table-copy"><p>کلکسیون تو. سبک نبرد تو.</p><h1>با کدام کارت وارد می‌شوی؟</h1></div>
        <button class="featured-hand" style="--card-count:${featured.length}" data-action="open-collection" aria-label="دیدن کلکسیون کارت‌ها">
          <span class="table-orbit" aria-hidden="true"></span>
          ${featured.map((card, index) => card ? `<span class="featured-card rarity-${escapeHtml(card.rarity)}" style="--card-index:${index}"><span class="featured-card__art" style="background-image:url('${escapeHtml(card.image_url)}')"></span><span class="featured-card__rarity">${escapeHtml(card.rarity.toUpperCase())}</span><span class="featured-card__name" dir="auto">${escapeHtml(card.display_name || card.name)}</span>${cardStatStrip(card)}</span>` : `<span class="featured-card featured-card--back" style="--card-index:${index}" aria-hidden="true"><span>${lobbyIcon("cards")}</span><b dir="ltr">TB</b></span>`).join("")}
        </button>
        <button class="collection-link" data-action="open-collection">${state.featuredCards.length ? "مشاهده کلکسیون" : "کارت‌هایت را کشف کن"} ${lobbyIcon("arrow")}</button>
      </div>
      <div class="battle-console">
        <div class="battle-mode-list">
          ${SHOW_QUICK_MODE_ENTRY ? `<button class="battle-mode battle-mode--quick" data-action="enter-quick" ${state.loading ? "disabled" : ""}>
            <span class="battle-mode__icon">${lobbyIcon("quick")}</span>
            <span class="battle-mode__copy"><strong>ورود به نبرد</strong><small>حریف واقعی · یک راند · یک انتخاب</small></span>
            <span class="battle-mode__meta"><em>${lobbyIcon("arrow")}</em></span>
          </button>` : ""}
          <button class="battle-mode battle-mode--solo" data-action="enter-three" ${state.loading ? "disabled" : ""}>
            <span class="battle-mode__icon">${lobbyIcon("solo")}</span>
            <span class="battle-mode__copy"><strong>نبرد سه‌راندی</strong><small>حریف واقعی یا تمرین با ASO</small></span>
            <span class="battle-mode__meta"><em>${lobbyIcon("arrow")}</em></span>
          </button>
        </div>
      </div>
      <button class="lobby-reward" data-action="hub-progress"><span class="lobby-reward__icon">${lobbyIcon("cards")}</span><span><strong>پاداش روزانه</strong><small>${p?.claim?.pool_exhausted ? "کاتالوگ کارت Normal ندارد" : p?.claim?.can_claim ? "کارت روزانه‌ات منتظر توست" : p?.claim ? "مأموریت‌ها و زمان پاداش بعدی" : "پاداش‌ها و مأموریت‌های کارت"}</small></span>${lobbyIcon("arrow")}</button>
      ${bottomNav("game")}
    </section>`;
}

let friendlySelected=false;
let customSettings: {quick_friendly_enabled:boolean;order_contact?:string|null}={quick_friendly_enabled:false};
function quickMenuTemplate(): string {
  const invite = state.incomingInvite;
  return `
    <section class="screen quick-menu-screen">
      <header class="section-header"><button class="icon-button" data-action="home" aria-label="بازگشت">←</button><div><p class="eyebrow">QUICK MODE</p><h2>${invite ? "دعوت نبرد" : "حریفت را پیدا کن"}</h2></div></header>
      ${customSettings.quick_friendly_enabled && !invite ? `<div><button class="secondary-button" data-action="quick-friendly" aria-pressed="${friendlySelected}">کارت‌های شخصی‌سازی‌شده: ${friendlySelected ? "روشن" : "خاموش"}</button><p>کارت سفارشی فقط برای مأموریت‌هایی حساب می‌شه که اجازه‌ش رو می‌دن.</p></div>` : ""}
      ${customSettings.order_contact ? `<a href="${escapeHtml(customSettings.order_contact)}" target="_blank" rel="noopener">سفارش کارت سفارشی از ادمین</a>` : ""}
      <div class="quick-hero glass-panel">
        <span class="quick-hero__mark">Q</span>
        <div><strong>${invite ? "یک بازیکن منتظر توست" : "یک نبرد، یک کارت، یک ویژگی"}</strong><p>${invite ? (!state.incomingInviteInfo ? "در حال بررسی نوع دعوت…" : state.incomingInviteInfo.variant.startsWith("friendly") ? "دعوت کوییک با امکان استفاده از کارت سفارشی" : "دعوت Quick اصلی؛ پاداش رقابتی عادی") : "انتخاب کارت و حرکت اول نهایی است و قابل تغییر نیست."}</p></div>
      </div>
      ${invite ? `
        <button class="primary-button" data-action="accept-invite" ${state.loading || !state.incomingInviteInfo ? "disabled" : ""}>پذیرش دعوت</button>
        <button class="secondary-button" data-action="dismiss-invite">رد کردن</button>
      ` : `
        <div class="quick-options">
          <button class="mode-card" data-action="quick-random" ${state.loading ? "disabled" : ""}><span class="mode-card__icon">⌁</span><div><strong>حریف تصادفی</strong><small>اتصال خودکار به یک بازیکن</small></div><i>←</i></button>
          <button class="mode-card" data-action="quick-invite" ${state.loading ? "disabled" : ""}><span class="mode-card__icon">↗</span><div><strong>دعوت با لینک</strong><small>لینک ۵ دقیقه‌ای برای دوستت</small></div><i>←</i></button>
        </div>
      `}
      <div class="rule-strip"><span>۵:۰۰</span><p>اگر کسی درخواست را نپذیرد، خودکار منقضی می‌شود.</p></div>
    </section>`;
}

function quickWaitTemplate(): string {
  const quick = state.quick;
  const expired = quick?.status === "expired";
  const cancelled = quick?.status === "cancelled";
  const seconds = Math.max(0, Math.ceil((new Date(quick?.expires_at || 0).getTime() - Date.now()) / 1000));
  const time = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  return `
    <section class="screen quick-wait-screen">
      <header class="section-header"><button class="icon-button" data-action="cancel-quick" aria-label="بازگشت">←</button><div><p class="eyebrow">MATCHMAKING</p><h2>${expired ? "زمان درخواست تمام شد" : cancelled ? "درخواست لغو شد" : "در جستجوی حریف"}</h2></div></header>
      <div class="radar ${expired || cancelled ? "is-stopped" : ""}"><i></i><i></i><span>VS</span></div>
      <div class="waiting-copy">
        <strong>${expired ? "درخواست منقضی شد" : cancelled ? "به پایگاه برگرد" : quick?.source === "invite_link" ? "منتظر پذیرش دعوت" : "در حال اتصال تصادفی"}</strong>
        <p>${quick?.message || (expired ? "برای ساخت درخواست جدید دوباره تلاش کن." : "این صفحه را باز نگه دار؛ به محض ورود حریف نبرد شروع می‌شود.")}</p>
      </div>
      <div class="wait-panel glass-panel">
        <div><small>مهلت باقی‌مانده</small><strong class="countdown">${time}</strong></div>
        ${quick?.invite_url && !expired && !cancelled ? `<button class="share-button" data-action="share-invite" data-url="${quick.invite_url}">اشتراک لینک دعوت</button>` : ""}
        ${expired || cancelled ? `<button class="primary-button" data-action="enter-quick">درخواست جدید</button>` : `<button class="secondary-button" data-action="cancel-quick">لغو درخواست</button>`}
      </div>
    </section>`;
}

function threeMenuTemplate(): string {
  const invite = state.incomingThreeInvite;
  return `<section class="screen quick-menu-screen">
    <header class="section-header"><button class="icon-button" data-action="home" aria-label="بازگشت">←</button><div><p class="eyebrow">THREE ROUNDS</p><h2>${invite ? "دعوت نبرد سه‌راندی" : "نبرد سه‌راندی"}</h2></div></header>
    <div class="quick-hero glass-panel"><span class="quick-hero__mark">3</span><div><strong>یک کارت، سه راند</strong><p>هر راوند یک ویژگی تازه و در کل مسابقه فقط یک ابیلیتی از موجودی مشترک Quick. زمین با ابیلیتی قابل تغییر است؛ اولین نفر با دو برد پیروز می‌شود.</p></div></div>
    ${invite ? `<button class="primary-button" data-action="accept-three" ${state.loading ? "disabled" : ""}>پذیرش دعوت</button><button class="secondary-button" data-action="dismiss-three">رد کردن</button>` : `<div class="quick-options">
      <button class="mode-card" data-action="three-random" ${state.loading ? "disabled" : ""}><span class="mode-card__icon">⌁</span><div><strong>حریف تصادفی واقعی</strong><small>اتصال خودکار به بازیکن دیگر</small></div><i>←</i></button>
      <button class="mode-card" data-action="three-invite" ${state.loading ? "disabled" : ""}><span class="mode-card__icon">↗</span><div><strong>دعوت دوست با لینک</strong><small>لینک دعوت پنج دقیقه‌ای</small></div><i>←</i></button>
      <button class="mode-card" data-action="enter-arena"><span class="mode-card__icon">✦</span><div><strong>تمرین با ASO</strong><small>نبرد تمرینی سه‌راندی</small></div><i>←</i></button>
    </div>`}
  </section>`;
}

function threeWaitTemplate(): string {
  const match = state.three;
  const closed = match?.status === "expired" || match?.status === "cancelled";
  const seconds = Math.max(0, Math.ceil((new Date(match?.expires_at || 0).getTime() - Date.now()) / 1000));
  return `<section class="screen quick-wait-screen">
    <header class="section-header"><button class="icon-button" data-action="cancel-three" aria-label="بازگشت">←</button><div><p class="eyebrow">THREE ROUNDS</p><h2>${closed ? "درخواست پایان یافت" : "در جستجوی حریف"}</h2></div></header>
    <div class="radar ${closed ? "is-stopped" : ""}"><i></i><i></i><span>VS</span></div>
    <div class="waiting-copy"><strong>${closed ? "حریف پیدا نشد" : match?.source === "invite_link" ? "منتظر پذیرش دوستت هستیم" : "در حال اتصال تصادفی"}</strong><p>پس از ورود حریف، کارت خود را انتخاب می‌کنی.</p></div>
    <div class="wait-panel glass-panel"><div><small>مهلت باقی‌مانده</small><strong class="countdown">${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}</strong></div>
    ${match?.invite_url && !closed ? `<button class="share-button" data-action="share-three" data-url="${escapeHtml(match.invite_url)}">اشتراک لینک دعوت</button>` : ""}
    <button class="secondary-button" data-action="cancel-three">${closed ? "بازگشت" : "لغو درخواست"}</button></div>
  </section>`;
}

function arenaRuleText(arena?: {
  effects?: ArenaEffect[];
  boost_stat?: StatKey; boost_amount?: number; requires_card_type_match?: boolean;
  abilities_enabled?: boolean; passives_enabled?: boolean;
}): string {
  const types: Record<StatKey, string> = {power:'قدرتی',speed:'سرعتی',iq:'هوشی',popularity:'محبوبیتی'};
  const parts = (arena?.effects || []).map(effect =>
    `${escapeHtml(effect.label || (effect.card_type ? "کارت‌های "+types[effect.card_type] : "کارت‌ها"))}: ${labels[effect.stat].title} <bdi dir="ltr">${effect.delta > 0 ? '+' : ''}${effect.delta}</bdi>`);
  if (!arena?.effects && arena?.boost_stat && arena.boost_amount) {
    parts.push(`${arena.requires_card_type_match === false ? 'همهٔ کارت‌ها' : 'کارت‌های '+types[arena.boost_stat]}: ${labels[arena.boost_stat].title} <bdi dir="ltr">+${arena.boost_amount}</bdi>`);
  }
  if (arena?.abilities_enabled === false) parts.push('Ability غیرفعال');
  if (arena?.passives_enabled === false) parts.push('Passive غیرفعال');
  return parts.join(' · ') || 'بدون تغییر عددی برای نوع کارت‌ها';
}

function signedModifier(value: number): string {
  return value < 0 ? `− ${Math.abs(value)}` : `+ ${value}`;
}

function threeMatchTemplate(): string {
  const match = state.three;
  const mine = match?.rounds_won?.[String(match.user_id)] ?? 0;
  const rival = match?.rounds_won?.[String(match.opponent_id)] ?? 0;
  const last = match?.last_round;
  const myLast = last?.values[String(match?.user_id)];
  const rivalLast = last?.values[String(match?.opponent_id)];
  return `<section class="screen quick-match-screen">
    ${arenaArt(match?.arena?.background_url)}
    <header class="quick-match-hud glass-panel"><div><small>نبرد سه‌راندی</small><strong>${match?.arena?.emoji ?? "◇"} ${escapeHtml(match?.arena?.name_fa ?? "میدان")}</strong></div><div class="versus-chip"><span>${mine}</span><i>VS</i><span>${rival}</span></div></header>
    ${roundTrack(match?.round ?? 1)}
    ${duel(match?.my_card, match?.opponent_card, match?.my_values)}
    <div class="arena-banner"><span>${match?.arena?.emoji ?? "◇"}</span><div><small>قانون زمین</small><strong>${escapeHtml(match?.arena?.name_fa ?? 'میدان')}</strong><p>${arenaRuleText(match?.arena)}</p></div></div>
    ${last ? `<div class="glass-panel" style="padding:12px;margin:10px 0"><strong>راند ${last.round}: ${last.winner_id === null ? "مساوی" : last.winner_id === match?.user_id ? "برد تو" : "برد حریف"}</strong><p>${myLast ? `${labels[myLast.stat].title} ${myLast.base}${myLast.boost ? ` ${signedModifier(myLast.boost)}` : ""} = ${myLast.total}` : "—"} · ${rivalLast ? `${labels[rivalLast.stat].title} ${rivalLast.base}${rivalLast.boost ? ` ${signedModifier(rivalLast.boost)}` : ""} = ${rivalLast.total}` : "—"}</p></div>` : ""}
    <div class="decision-panel glass-panel">${match?.phase === "stat_selection" ? threeAbilityTemplate(match) : ""}${match?.phase === "card_selection" || match?.my_stat_locked ? `<div class="choice-locked"><span>✓</span><strong>انتخابت ثبت شد</strong><p>منتظر تصمیم حریف هستیم…</p></div>` : `<div class="decision-title"><small>هر ویژگی فقط یک بار</small><strong>ویژگی راند ${match?.round ?? 1} را انتخاب کن</strong></div><div class="stat-grid quick-stat-grid">${(Object.keys(labels) as StatKey[]).map((key) => `<button class="stat-button ${(match?.my_boosts?.[key] ?? 0) > 0 ? "is-boosted" : ""}" data-action="three-stat" data-value="${key}" ${(match?.available_stats || []).includes(key) && !state.loading ? "" : "disabled"}><span>${labels[key].short}</span><strong>${match?.my_values?.[key] ?? "—"}</strong><small>${labels[key].title}${match?.my_boosts?.[key] ? ` ${signedModifier(match.my_boosts[key])} تغییر` : ""}</small></button>`).join("")}</div>`}</div>
  </section>`;
}

function threeAbilityTemplate(match: ThreeRoundAbilityState, action = "three-ability"): string {
  const used = match.my_ability_used;
  const locked = match.my_stat_locked || state.loading;
  return `<div class="three-ability-panel"><div class="decision-title"><small>موجودی مشترک با Quick</small><strong>ابیلیتی · فقط یک بار در کل مسابقه</strong></div>
    ${used ? `<p>✓ ${escapeHtml(match.my_ability?.title || "ابیلیتی")} در راوند ${match.my_ability?.round ?? "—"} استفاده شد.</p>`
      : match.abilities_enabled === false ? `<p>در این زمین ابیلیتی غیرفعال است؛ موجودی تو مصرف نشده.</p>`
      : match.my_stat_locked ? `<p>برای این راوند ویژگی را ثبت کردی؛ اگر مسابقه ادامه پیدا کند، می‌توانی ابیلیتی را در راوند بعد مصرف کنی.</p>`
      : match.abilities?.length ? `<details class="three-ability-menu" ${threeAbilityMenuOpen ? "open" : ""}><summary>انتخاب ابیلیتی (${match.abilities.length} نوع موجود)</summary><p>قبل از انتخاب ویژگی استفاده کن، یا برای راوند بعد نگه دار. قفل ویژگی در این مود ابیلیتی ندارد.</p><div class="ability-list">${match.abilities.map(ability => `<button data-action="${action}" data-value="${escapeHtml(ability.ability_key)}" ${locked ? "disabled" : ""}><div><strong>${escapeHtml(ability.title)}</strong><small>${escapeHtml(ability.description)}</small></div><span>×${ability.quantity}</span></button>`).join("")}</div></details>`
      : `<p>فعلاً ابیلیتی قابل استفاده‌ای در موجودی نداری.</p>`}
  </div>`;
}

function moderationDrawTemplate(message?: string): string {
  return `<section class="screen result-screen"><div class="glass-panel" style="padding:24px;margin:24px 12px"><h2>🤝 نبرد مساوی شد</h2><p>${escapeHtml(message || 'بازی با تصمیم مدیریت تمام شد.')}</p><button class="primary-button" data-action="home">بازگشت به منوی اصلی</button></div></section>`;
}

function threeResultTemplate(): string {
  const match = state.three;
  const report = match?.report;
  if (report?.moderation_closed) return moderationDrawTemplate(report.message);
  const tie = report?.is_tie;
  const won = report?.winner_id === match?.user_id;
  const mine = report?.rounds_won?.[String(match?.user_id)] ?? 0;
  const rival = report?.rounds_won?.[String(match?.opponent_id)] ?? 0;
  const earned = report?.rewards?.[String(match?.user_id)];
  return `<section class="screen result-screen quick-result-screen">
    ${arenaArt(match?.arena?.background_url)}
    ${resultCrest(tie ? "tie" : won ? "win" : "loss", tie ? "نبرد مساوی شد" : won ? "تو برنده شدی" : "حریف برنده شد")}
    ${combatCard(match?.my_card, "player")}
    <p>${report?.forfeit ? "نبرد به‌خاطر پایان مهلت انتخاب تمام شد." : `${report?.rounds.length ?? 0} راوند انجام شد؛ آخرین میدان: ${escapeHtml(match?.arena?.name_fa ?? "میدان")}.`}</p>
    <div class="reward-panel glass-panel"><div><small>برد راندها</small><strong>${mine} — ${rival}</strong></div></div>
    ${rewardTiles(earned)}
    ${playerProgress(state.resultProfile)}
    ${(report?.rounds || []).map((round) => { const a = round.values[String(match?.user_id)]; const b = round.values[String(match?.opponent_id)]; return `<article class="result-breakdown glass-panel"><header><strong>راند ${round.round}: ${round.winner_id === null ? "مساوی" : round.winner_id === match?.user_id ? "برد تو" : "برد حریف"}</strong>${round.arena ? `<small>${escapeHtml(round.arena.name_fa)}</small>` : ""}</header><div class="result-value"><span>تو</span><bdi>${a ? `${labels[a.stat].title}: ${a.base} ${signedModifier(a.boost)} = ${a.total}` : "—"}</bdi></div><div class="result-value"><span>حریف</span><bdi>${b ? `${labels[b.stat].title}: ${b.base} ${signedModifier(b.boost)} = ${b.total}` : "—"}</bdi></div></article>`; }).join("")}
    <button class="primary-button" data-action="enter-three">نبرد سه‌راندی دوباره</button><button class="secondary-button" data-action="home">بازگشت به پایگاه</button>
  </section>`;
}

function cardsTemplate(): string {
  const multiplayer = state.playMode === "quick" || state.playMode === "three";
  const arena = state.playMode === "quick" ? state.quick?.arena : state.three?.arena;
  const arenaName = arena && ("name" in arena ? arena.name : arena.name_fa);
  const cards = state.cards.map((card) => {
    const selected = state.selected?.card_id === card.card_id;
    return `<button class="card-choice rarity-${escapeHtml(card.rarity)} ${selected ? "is-selected" : ""}" data-action="select-card" data-id="${escapeHtml(card.card_id)}" aria-pressed="${selected}">
      <span class="card-choice__art">${portrait(card)}</span>
      <span class="card-choice__shade"></span>
      <span class="card-choice__name" dir="auto">${escapeHtml(card.display_name || card.name)}</span>
      <span class="card-choice__rarity">${escapeHtml(card.rarity.toUpperCase())}</span>
      ${cardStatStrip(card)}
    </button>`;
  }).join("");
  return `
    <section class="screen cards-screen">
      <header class="section-header"><button class="icon-button" data-action="back" aria-label="بازگشت">←</button><div><p class="eyebrow">${multiplayer ? state.playMode === "three" ? "THREE ROUNDS" : "QUICK MODE" : "SOLO ARENA"}</p><h2>${arenaName ? `${escapeHtml(arenaName)} · کارتت را انتخاب کن` : "قهرمانت را انتخاب کن"}</h2></div></header>
      ${!multiplayer ? `<div class="difficulty" role="group" aria-label="درجه سختی">
        ${(["easy", "medium", "hard"] as Difficulty[]).map((item) => `<button data-action="difficulty" data-value="${item}" class="difficulty__item ${state.difficulty === item ? "is-active" : ""}">${item === "easy" ? "آسان" : item === "medium" ? "تاکتیکی" : "بی‌رحم"}</button>`).join("")}
      </div>` : `<p class="card-selection-note">${state.cards.length.toLocaleString("fa-IR")} کارت قابل بازی · فهرست را بالا و پایین بکش و بعد انتخابت را ثبت کن.</p>`}
      <div class="card-grid" aria-label="کارت‌های شما">${state.loading ? skeletons() : cards || `<p class="empty-state">کارتی برای نمایش پیدا نشد.</p>`}</div>
      <div class="selection-dock glass-panel ${state.selected ? "is-visible" : ""}">
        <div><small>انتخاب تو</small><strong dir="auto">${state.selected ? escapeHtml(state.selected.display_name || state.selected.name) : "یک کارت انتخاب کن"}</strong></div>
        <button class="primary-button primary-button--compact" data-action="start" ${!state.selected || state.loading ? "disabled" : ""}>${state.loading ? "در حال ثبت…" : multiplayer ? "ثبت این کارت" : "شروع نبرد"}</button>
      </div>
    </section>`;
}

function quickMatchTemplate(): string {
  const quick = state.quick;
  const arena = quick?.arena;
  const waitingForOpponent = (
    (quick?.phase === "card_selection" && quick.my_card_locked)
    || (quick?.phase === "ability_selection" && quick.my_ability_locked)
    || (quick?.phase === "stat_selection" && quick.my_stat_locked)
  );
  const phaseTitle = quick?.phase === "ability_selection" ? "توانایی تاکتیکی" : quick?.phase === "stat_selection" ? "ویژگی نهایی" : "انتخاب کارت";
  const arenaEffects = arenaRuleText(arena);
  return `
    <section class="screen quick-match-screen">
      ${arenaArt(arena?.background_url)}
      <header class="quick-match-hud glass-panel">
        <div><small>QUICK</small><strong>${phaseTitle}</strong></div>
        <div class="versus-chip"><span>تو</span><i>VS</i><span>حریف</span></div>
      </header>
      ${duel(quick?.my_card, quick?.opponent_card, quick?.my_final_values)}
      ${arena ? `<div class="arena-banner"><span>${arena.emoji || "◇"}</span><div><small>میدان</small><strong>${arena.name}</strong><p>${arenaEffects || "بدون تغییر عددی برای نوع کارت‌ها"}</p></div></div>` : ""}
      <div class="decision-panel glass-panel">
        ${waitingForOpponent ? `
          <div class="choice-locked"><span>✓</span><strong>انتخابت ثبت و قفل شد</strong><p>منتظر تصمیم حریف هستیم…</p></div>
        ` : quick?.phase === "ability_selection" ? `
          <div class="decision-title"><small>یک بار مصرف</small><strong>Ability را انتخاب کن</strong></div>
          <div class="ability-list">
            ${(quick.abilities || []).map((ability) => `<button data-action="quick-ability" data-value="${ability.ability_key}"><div><strong>${escapeHtml(ability.title)}</strong><small>${escapeHtml(ability.description)}</small></div><span>×${ability.quantity}</span></button>`).join("")}
            <button data-action="quick-ability" data-value="skip"><div><strong>بدون Ability</strong><small>مستقیم به انتخاب ویژگی برو</small></div><span>←</span></button>
          </div>
        ` : quick?.phase === "stat_selection" ? `
          <div class="decision-title"><small>انتخاب نهایی و غیرقابل تغییر</small><strong>با کدام ویژگی حمله می‌کنی؟</strong></div>
          ${quick.scoring_rule === "sum_selected_stats_v1" ? "<p>امتیاز هر کارت از جمع ویژگی انتخابی تو و حریف به دست می‌آید؛ عدد هر دکمه فقط سهم آن ویژگی است.</p>" : ""}
          <div class="stat-grid quick-stat-grid">
            ${(Object.keys(labels) as StatKey[]).map((key) => {
              const enabled = (quick.allowed_stats || []).includes(key) && !state.loading;
              return `<button class="stat-button" data-action="quick-stat" data-value="${key}" ${enabled ? "" : "disabled"}><span>${labels[key].short}</span><strong>${quick.my_final_values?.[key] ?? quick.my_card?.[key] ?? "—"}</strong><small>${labels[key].title}</small></button>`;
            }).join("")}
          </div>
        ` : `<div class="choice-locked"><span>✓</span><strong>کارتت ثبت شد</strong><p>منتظر انتخاب کارت حریف…</p></div>`}
        ${state.loading ? `<div class="turn-progress"><span></span><p>در حال ثبت انتخاب…</p></div>` : ""}
      </div>
    </section>`;
}

function quickResultTemplate(): string {
  const quick = state.quick;
  const report = quick?.report;
  if (report?.moderation_closed) return moderationDrawTemplate(report.message);
  const tie = report?.is_tie;
  const won = !tie && report?.winner_id === quick?.user_id;
  const mine = quick && report?.breakdown?.[String(quick.user_id)];
  const opponent = quick?.opponent_id != null ? report?.breakdown?.[String(quick.opponent_id)] : undefined;
  const earned = report?.rewards?.[String(quick?.user_id)];
  const calculation = mine?.scored_stats && opponent?.scored_stats
    ? `<details class="result-breakdown glass-panel">
        <summary>محاسبهٔ امتیاز Quick</summary>
        <p>ویژگی‌های انتخاب‌شده برای هر دو کارت جمع می‌شوند. اثر زمین، Passive و Ability پیش از جمع اعمال شده است.</p>
        <div class="result-value"><span>تو</span><bdi>${mine.scored_stats.map((stat, index) => `${labels[stat].title} ${mine.final_components?.[index] ?? "—"}`).join(" + ")} = ${mine.final_value}</bdi></div>
        <div class="result-value"><span>حریف</span><bdi>${opponent.scored_stats.map((stat, index) => `${labels[stat].title} ${opponent.final_components?.[index] ?? "—"}`).join(" + ")} = ${opponent.final_value}</bdi></div>
      </details>`
    : "";
  return `
    <section class="screen result-screen quick-result-screen">
      ${arenaArt(quick?.arena?.background_url)}
      ${resultCrest(tie ? "tie" : won ? "win" : "loss", tie ? "نبرد مساوی شد" : won ? "تصمیم تو برنده شد" : "حریف این نبرد را برد")}
      ${duel(quick?.my_card, quick?.opponent_card, quick?.my_final_values, tie ? "tie" : won ? "win" : "loss")}
      <p>${report?.forfeit ? "نتیجه به‌خاطر پایان مهلت انتخاب ثبت شد." : mine?.scored_stats ? "امتیاز هر کارت از جمع ویژگی انتخابی دو بازیکن به دست آمد. برای توضیح بیشتر، محاسبهٔ امتیاز را باز کن." : "ویژگی انتخابی هر بازیکن مقایسه شد."}</p>
      <div class="reward-panel glass-panel"><div><small>امتیاز Quick</small><strong>${mine?.scored_stats ? "جمع دو ویژگی" : mine ? labels[mine.selected_stat].short : "—"}</strong></div><div class="reward-list"><span><small>YOU</small><strong>${mine?.final_value ?? "—"}</strong></span><span><small>RIVAL</small><strong>${opponent?.final_value ?? "—"}</strong></span></div></div>
      ${rewardTiles(earned)}
      ${playerProgress(state.resultProfile)}
      ${calculation}
      <button class="primary-button" data-action="enter-quick">Quick دوباره</button>
      <button class="secondary-button" data-action="home">بازگشت به پایگاه</button>
    </section>`;
}

function battleTemplate(): string {
  const fight = state.fight;
  const round = state.lastRound;
  const available = round?.available_stats ?? fight?.available_stats ?? [];
  return `
    <section class="screen battle-screen">
      ${arenaArt(fight?.arena.background_url)}
      <header class="battle-hud glass-panel">
        <div><small>راند</small><strong>${round?.next_round && !round.game_over ? round.next_round : fight?.current_round ?? 1}<span>/3</span></strong></div>
        <div class="round-score" aria-label="امتیاز راند"><span class="score-player">${round?.player_rounds_won ?? 0}</span><i></i><span class="score-ai">${round?.ai_rounds_won ?? 0}</span></div>
        <div class="arena-name"><small>میدان</small><strong>${fight?.arena.name_fa ?? "—"}</strong></div>
      </header>
      ${roundTrack(round?.next_round && !round.game_over ? round.next_round : fight?.current_round ?? 1)}
      ${duel(fight?.player_card, fight?.ai_card, fight?.my_values)}
      <div class="arena-banner"><span>${fight?.arena.emoji ?? '◇'}</span><div><small>قانون زمین</small><strong>${escapeHtml(fight?.arena.name_fa ?? 'میدان')}</strong><p>${arenaRuleText(fight?.arena)}</p></div></div>
      <div class="opponent-callout"><span>ASO</span><p>${round?.aso_dialog ?? fight?.aso_dialog ?? "در حال ورود حریف..."}</p></div>
      <div class="stat-console glass-panel">
        ${fight ? threeAbilityTemplate(fight, "solo-ability") : ""}
        <div class="console-title"><div><small>حرکت بعدی</small><strong>ویژگی حمله را انتخاب کن</strong></div></div>
        <div class="stat-grid">
          ${(Object.keys(labels) as StatKey[]).map((key) => {
            const value = fight?.my_values?.[key] ?? fight?.player_card[key] ?? 0;
            const enabled = available.includes(key) && !state.loading && !round?.game_over;
            return `<button class="stat-button ${(fight?.my_boosts?.[key] ?? 0) > 0 ? "is-boosted" : ""}" data-action="stat" data-value="${key}" ${enabled ? "" : "disabled"}><span>${labels[key].short}</span><strong>${value}</strong><small>${labels[key].title}</small></button>`;
          }).join("")}
        </div>
        ${state.loading ? `<div class="turn-progress"><span></span><p>در حال تحلیل حرکت حریف...</p></div>` : ""}
      </div>
    </section>`;
}

function resultTemplate(): string {
  const result = state.lastRound?.final_result;
  const won = result?.winner === "player";
  const rewards = result?.rewards ?? {};
  return `
    <section class="screen result-screen">
      ${arenaArt(state.fight?.arena.background_url)}
      ${resultCrest(result?.winner === "tie" ? "tie" : won ? "win" : "loss", won ? "میدان برای توست" : result?.winner === "tie" ? "نبرد مساوی شد" : "این نبرد تمام شد")}
      ${combatCard(state.fight?.player_card, "player")}
      <p>${result?.aso_dialog ?? "نتیجه نبرد ثبت شد."}</p>
      <div class="reward-panel glass-panel">
        <div><small>نتیجه</small><strong>${state.lastRound?.player_rounds_won ?? 0} — ${state.lastRound?.ai_rounds_won ?? 0}</strong></div>
      </div>
      ${rewardTiles(rewards)}
      ${playerProgress(state.resultProfile)}
      <button class="primary-button" data-action="again">نبرد دوباره</button>
      <button class="secondary-button" data-action="home">بازگشت به پایگاه</button>
    </section>`;
}

function skeletons(): string {
  return Array.from({ length: 4 }, () => `<div class="card-skeleton"></div>`).join("");
}

function profileErrorMessage(error: unknown): string {
  if (!window.Telegram?.WebApp?.initData) {
    return "اطلاعات ورود تلگرام دریافت نشد. مینی‌اپ را از دکمه داخل ربات باز کن.";
  }
  if (error instanceof ApiError && error.code === "invalid_init_data") {
    return "ورود تلگرام منقضی یا نامعتبر است. مینی‌اپ را ببند و دوباره از ربات باز کن.";
  }
  return error instanceof Error ? error.message : "اطلاعات بازیکن دریافت نشد.";
}

async function refreshProfile(): Promise<void> {
  state.profileStatus = "loading";
  state.profileError = undefined;
  try {
    state.profile = await api.profile(() => {
      if (state.screen === "profileHub") render();
    });
    state.profileStatus = "ready";
    refreshFeaturedCards();
  } catch (error) {
    state.profileStatus = "error";
    state.profileError = profileErrorMessage(error);
    throw error;
  }
}

async function refreshResultProfile(): Promise<void> {
  try {
    await refreshProfile();
    if (["quickResult", "threeResult", "result"].includes(state.screen)) {
      state.resultProfile = state.profile;
      render();
    }
  } catch { /* The settled rewards remain visible even if profile refresh fails. */ }
}

let featuredRequest = 0;
function refreshFeaturedCards(): void {
  const request = ++featuredRequest;
  // Optional artwork must never block authentication, startup, or navigation.
  void api.cardPage({ limit: 3, sort: "rarity" }).then((page) => {
    if (request !== featuredRequest) return;
    state.featuredCards = page.cards.slice(0, 3);
    if (state.screen === "lobby") render();
  }).catch(() => undefined);
}

async function retryProfile(): Promise<void> {
  if (state.profileStatus === "loading") return;
  const pending = refreshProfile();
  render();
  try {
    await pending;
    haptic("success");
  } catch (error) {
    showToast(profileErrorMessage(error));
  } finally {
    render();
  }
}

async function openProfileHub(): Promise<void> {
  stopQuickPolling();
  state.screen = "profileHub";
  state.loading = true;
  render();
  try {
    await refreshProfile();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "پروفایل دریافت نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function loadCollection(page = state.collectionPage): Promise<void> {
  state.collectionPage = Math.max(1, page);
  state.loading = true;
  render();
  try {
    state.collection = await api.cardPage({
      page: state.collectionPage,
      limit: 20,
      rarity: state.collectionRarity,
      sort: state.collectionSort,
      query: state.collectionQuery,
    });
    state.collectionPage = state.collection.page;
  } catch (error) {
    showToast(error instanceof Error ? error.message : "کلکسیون دریافت نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function openCollection(): Promise<void> {
  stopQuickPolling();
  state.screen = "collection";
  state.detailCard = undefined;
  state.saleReceipt = undefined; state.upgradeRewardCard = undefined;
  render();
  await loadCollection(1);
}

async function openCardDetail(cardId: string): Promise<void> {
  state.upgradeRewardCard = undefined;
  state.cardDetailSection = "details";
  state.pendingUpgrade = undefined;
  state.pendingSale = undefined;
  state.pendingCopyFusion = undefined;
  const localCard = state.collection?.cards.find((card) => card.card_id === cardId);
  state.detailCard = localCard;
  render();
  try {
    state.detailCard = await api.cardDetail(cardId);
    render();
  } catch (error) {
    state.detailCard = undefined;
    showToast(error instanceof Error ? error.message : "جزئیات کارت دریافت نشد");
    render();
  }
}

async function previewUpgrade(): Promise<void> {
  if (!state.detailCard || state.loading) return;
  state.loading = true;
  render();
  try {
    state.pendingUpgrade = await api.upgradePreview(state.detailCard.card_id);
  } catch (error) {
    showToast(error instanceof Error ? error.message : "پیش‌نمایش ارتقا دریافت نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function confirmUpgrade(): Promise<void> {
  const card = state.detailCard;
  const upgrade = state.pendingUpgrade;
  if (!card || !upgrade?.upgrade_key || state.loading) return;
  state.loading = true;
  render();
  try {
    const result = await api.upgradeCard(card.card_id, upgrade.upgrade_key);
    state.profile = { ...(state.profile || {} as ProfileData), ...result.profile };
    state.upgradeRewardCard = result.data.card;
    state.pendingUpgrade = undefined;
    try { state.detailCard = await api.cardDetail(result.data.card.card_id); } catch { /* The committed reward stays visible if refreshing fails. */ }
    await loadCollection(state.collectionPage);
    haptic("success");
    showEffect("upgrade");
    showToast(result.message, "success");
  } catch (error) {
    showToast(error instanceof Error ? error.message : "ارتقای کارت انجام نشد");
  } finally {
    state.loading = false;
    render();
    ui.querySelector('.card-upgrade-reward')?.scrollIntoView({ block: 'center' });
  }
}

async function activateCardForm(rarity: string): Promise<void> {
  const card = state.detailCard;
  if (!card || state.loading) return;
  state.loading = true; render();
  try {
    await api.activateCardForm(card.card_id, rarity);
    state.detailCard = await api.cardDetail(card.card_id);
    await loadCollection(state.collectionPage);
    showToast(`فرم ${rarity.toUpperCase()} فعال شد`, "success");
  } catch (error) { showToast(error instanceof Error ? error.message : "تغییر فرم انجام نشد"); }
  finally { state.loading = false; render(); }
}

async function confirmCopyFusion(): Promise<void> {
  const pending = state.pendingCopyFusion;
  if (!pending || state.loading) return;
  state.loading = true; render();
  try {
    const result = state.profile?.progression_v2_enabled && pending.preview
      ? await api.v2Upgrade(pending.cardId, pending.target, pending.requestKey!, pending.preview.config_version)
      : await api.fuseCopies(pending.cardId, pending.target);
    state.profile = { ...(state.profile || {} as ProfileData), ...result.profile };
    state.upgradeRewardCard = result.card;
    state.pendingCopyFusion = undefined;
    try { state.detailCard = await api.cardDetail(pending.cardId); } catch { /* The committed reward stays visible if refreshing fails. */ }
    await loadCollection(state.collectionPage);
    haptic("success");
    showEffect("upgrade");
    showToast(`ترکیب انجام شد؛ +${result.xp_gained} XP`, "success");
  } catch (error) { showToast(error instanceof Error ? error.message : "ترکیب نسخه‌ها انجام نشد"); }
  finally { state.loading = false; render(); ui.querySelector('.card-upgrade-reward')?.scrollIntoView({ block: 'center' }); }
}

async function openDecks(): Promise<void> {
  state.screen = "decks";
  state.detailCard = undefined;
  state.loading = true;
  render();
  try {
    const [decks, cards] = await Promise.all([api.decks(), state.cards.length ? Promise.resolve(state.cards) : api.cards()]);
    state.decks = decks;
    state.cards = cards;
  } catch (error) {
    showToast(error instanceof Error ? error.message : "دک‌ها دریافت نشدند");
  } finally {
    state.loading = false;
    render();
  }
}

function editDeck(deckId?: string): void {
  const deck = state.decks.find((item) => item.deck_id === deckId);
  state.deckEditor = deck ? { deckId: deck.deck_id, name: deck.deck_name, cardIds: deck.cards.map((card) => card.card_id) } : { name: "", cardIds: [] };
  render();
}

async function saveDeck(): Promise<void> {
  const editor = state.deckEditor;
  if (!editor || editor.cardIds.length !== 4 || state.loading) return;
  state.loading = true;
  render();
  try {
    const saved = editor.deckId
      ? await api.updateDeck(editor.deckId, editor.name.trim(), editor.cardIds)
      : await api.createDeck(editor.name.trim(), editor.cardIds);
    state.decks = editor.deckId ? state.decks.map((deck) => deck.deck_id === saved.deck_id ? saved : deck) : [saved, ...state.decks];
    state.deckEditor = undefined;
    await refreshProfile();
    haptic("success");
    showToast(editor.deckId ? "دک بروزرسانی شد" : "دک ساخته شد", "success");
  } catch (error) {
    showToast(error instanceof Error ? error.message : "ذخیره دک انجام نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function confirmDeleteDeck(): Promise<void> {
  const deckId = state.deleteDeckId;
  if (!deckId || state.loading) return;
  state.loading = true;
  render();
  try {
    await api.deleteDeck(deckId);
    state.decks = state.decks.filter((deck) => deck.deck_id !== deckId);
    state.deleteDeckId = undefined;
    await refreshProfile();
    showToast("دک حذف شد", "success");
  } catch (error) {
    showToast(error instanceof Error ? error.message : "حذف دک انجام نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function openProgress(): Promise<void> {
  state.screen = "progress"; state.loading = true; render();
  try { [state.claimStatus, state.missions] = await Promise.all([api.claimStatus(), api.missions()]); }
  catch (error) { showToast(error instanceof Error ? error.message : "پیشرفت دریافت نشد"); }
  finally { state.loading = false; render(); }
}

async function claimDaily(): Promise<void> {
  if (state.loading || !state.claimStatus?.can_claim) return;
  state.loading = true; render();
  try { const result = await api.claimDaily(); state.rewardCard = result.data.card || undefined; state.rewardTicket = result.data.reward_type === "silver_ticket"; state.rewardAbility = result.data.ability; state.profile = { ...(state.profile || {} as ProfileData), ...result.profile }; state.claimStatus = await api.claimStatus(); haptic("success"); showEffect("reward"); showToast(result.message, "success"); }
  catch (error) { showToast(error instanceof Error ? error.message : "دریافت کارت انجام نشد"); }
  finally { state.loading = false; render(); }
}

async function claimMission(missionId: string): Promise<void> {
  if (state.loading) return; state.loading = true; render();
  try {
    const result = await api.claimMission(missionId);
    const replayed = result.data.mission?.replayed === true;
    state.missionReward = result.message;
    state.missionRewardArt = replayed ? undefined : result.data.mission?.rewards?.find(r=>r.amount>0 && ["free_silver_claim","silver_ticket"].includes(r.kind))?.kind;
    state.rewardCard = replayed ? undefined : result.data.card || undefined;
    state.rewardTicket = false;
    state.rewardAbility = undefined;
    state.missions = await api.missions();
    await refreshProfile();
    if (!replayed) { haptic("success"); showEffect("reward"); }
    showToast(result.message, replayed ? "info" : "success");
  }
  catch (error) { showToast(error instanceof Error ? error.message : "دریافت پاداش انجام نشد"); }
  finally { state.loading = false; render(); }
}

async function openSkins(cardId: string): Promise<void> {
  if (state.loading) return; state.loading = true; render();
  try { state.skinPanel = { cardId, data: await api.cardSkins(cardId) }; state.detailCard = undefined; }
  catch (error) { showToast(error instanceof Error ? error.message : "پوسته‌ها دریافت نشدند"); }
  finally { state.loading = false; render(); }
}

async function mutateSkin(cardId: string, skinId: string | null, purchase = false): Promise<void> {
  if (state.loading) return; state.loading = true; render();
  try { if (purchase && skinId && state.profile?.progression_v2_enabled) { state.screen = "shop"; state.skinPanel = undefined; await quoteEconomy("skin:" + skinId); return; } if (purchase && skinId) await api.purchaseSkin(cardId, skinId); await api.activateSkin(cardId, skinId); state.skinPanel = { cardId, data: await api.cardSkins(cardId) }; await refreshProfile(); haptic("success"); showEffect("upgrade"); showToast(purchase ? "پوسته خریداری و فعال شد" : "ظاهر کارت تغییر کرد", "success"); }
  catch (error) { showToast(error instanceof Error ? error.message : "تغییر پوسته انجام نشد"); }
  finally { state.loading = false; render(); }
}

async function openShop(): Promise<void> {
  state.screen = "shop"; state.loading = true; state.fusion.preview = undefined;
  state.shopSection=undefined;state.selectedCoinPackage=undefined;state.shopCatalog=undefined;
  state.shopQuote = undefined; state.shopQuoteItem = undefined; state.abilityShopError = false; render();
  try {
    state.cards = await api.cards(); await refreshProfile();
    try {state.shopCatalog=await api.shopCatalog();}catch{showToast('اطلاعات سفارش‌ها دریافت نشد؛ فروشگاه را دوباره باز کن.');}
    if (state.profile?.progression_v2_enabled) {
      try { state.abilityShop = (await api.abilityShop()).products; }
      catch { state.abilityShopError = true; }
    }
  }
  catch (error) { showToast(error instanceof Error ? error.message : "کارت‌ها دریافت نشدند"); }
  finally { state.loading = false; render(); }
}

async function previewFusion(): Promise<void> {
  if (state.loading || state.fusion.cardIds.length !== 3 || !state.fusion.retainedId) return;
  state.loading = true; render();
  try { state.fusion.preview = await api.fusionPreview(state.fusion.cardIds, state.fusion.retainedId, state.fusion.target); }
  catch (error) { showToast(error instanceof Error ? error.message : "پیش‌نمایش Fusion انجام نشد"); }
  finally { state.loading = false; render(); }
}

async function executeFusion(): Promise<void> {
  const fusion = state.fusion;
  if (state.loading || !fusion.retainedId || !fusion.preview) return;
  state.loading = true; render();
  try { const result = await api.executeFusion(fusion.cardIds, fusion.retainedId, fusion.target); state.rewardCard = result.data.card || undefined; state.rewardTicket = false; state.rewardAbility = undefined; state.profile = { ...(state.profile || {} as ProfileData), ...result.profile }; state.cards = await api.cards(); state.fusion = { target: fusion.target, cardIds: [] }; haptic("success"); showEffect("upgrade"); showToast(result.message, "success"); }
  catch (error) { showToast(error instanceof Error ? error.message : "Fusion انجام نشد"); }
  finally { state.loading = false; render(); }
}

async function enterArena(): Promise<void> {
  state.playMode = "solo";
  state.screen = "cards";
  state.loading = true;
  render();
  try {
    state.cards = await api.cards();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "خطا در دریافت کارت‌ها");
  } finally {
    state.loading = false;
    render();
  }
}

async function loadMatchCards(mode: "quick" | "three"): Promise<void> {
  const match = state[mode];
  if (!match || match.phase !== "card_selection" || match.my_card_locked) return;
  const round = mode === "three" ? state.three?.round : 1;
  const key = `${mode}:${match.request_id}:${round}`;
  if (cardChoiceKey === key && Date.now() < cardChoiceRefreshAt) return;
  const requestedAt = Date.now();
  const cards = await api.cards(mode === "quick" ? match.request_id : undefined);
  if (state[mode] !== match) return;
  state.cards = mode === "three" ? cards.filter(card => card.origin !== "custom") : cards;
  state.selected = cardChoiceKey === key ? state.cards.find(card => card.card_id === state.selected?.card_id) : undefined;
  cardChoiceKey = key;
  // Private card artwork uses short-lived blob URLs. Ordinary cards stay cached for the selection.
  cardChoiceRefreshAt = state.cards.some(card => card.image_url?.startsWith("blob:"))
    ? requestedAt + 45_000
    : Infinity;
}

function stopQuickPolling(): void {
  if (quickPollTimer !== undefined) window.clearTimeout(quickPollTimer);
  quickPollTimer = undefined;
}

function syncQuickScreen(): void {
  const quick = state.quick;
  if (!quick) return;
  if (quick.status === "expired" || quick.status === "cancelled" || quick.status === "waiting") {
    state.screen = "quickWait";
  } else if (quick.phase === "card_selection" && !quick.my_card_locked) {
    state.playMode = "quick";
    state.screen = "cards";
  } else if (quick.phase === "completed") {
    const firstResult = state.screen !== "quickResult";
    if (firstResult && quick.report?.winner_id === quick.user_id && !quick.report.is_tie) showEffect("victory");
    state.screen = "quickResult";
    if (firstResult) void refreshResultProfile();
    stopQuickPolling();
  } else {
    state.screen = "quickMatch";
  }
}

function scheduleQuickPoll(delay = 2200): void {
  stopQuickPolling();
  if (accountRestrictedText) return;
  if (!state.quick || ["expired", "cancelled", "completed"].includes(state.quick.status)) return;
  quickPollTimer = window.setTimeout(() => void pollQuick(), delay);
}

async function pollQuick(): Promise<void> {
  const quick = state.quick;
  if (!quick) return;
  if (state.loading) { scheduleQuickPoll(900); return; }
  try {
    const updated = await api.quickStatus(quick.request_id);
    if (state.quick !== quick) return;
    if (state.loading) { scheduleQuickPoll(900); return; }
    state.quick = updated;
    await loadMatchCards("quick");
    if (state.quick !== updated) return;
    syncQuickScreen();
    render();
    scheduleQuickPoll();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "وضعیت مسابقه دریافت نشد");
    scheduleQuickPoll(4000);
  }
}

async function beginQuick(kind: "random" | "invite"): Promise<void> {
  state.resultProfile = undefined;
  state.loading = true;
  state.playMode = "quick";
  render();
  try {
    state.quick = kind === "random" ? await api.quickMatchmaking(friendlySelected ? "friendly" : "normal") : await api.createQuickInvite(friendlySelected ? "friendly" : "normal");
    state.selected = undefined;
    scheduleQuickPoll(900);
    await loadMatchCards("quick");
    syncQuickScreen();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "ساخت درخواست ممکن نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function acceptInvite(): Promise<void> {
  if (!state.incomingInvite) return;
  state.loading = true;
  render();
  try {
    state.quick = await api.acceptQuickInvite(state.incomingInvite);
    state.playMode = "quick";
    state.incomingInvite = undefined;
    await loadMatchCards("quick");
    syncQuickScreen();
    scheduleQuickPoll();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "پذیرش دعوت ممکن نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function submitQuickCard(): Promise<void> {
  if (!state.quick || !state.selected || state.loading) return;
  state.loading = true;
  render();
  try {
    state.quick = await api.quickCard(state.quick.request_id, state.selected.card_id);
    syncQuickScreen();
    haptic("success");
    scheduleQuickPoll();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "کارت ثبت نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function submitQuickAbility(abilityKey: string): Promise<void> {
  if (!state.quick || state.loading) return;
  state.loading = true;
  render();
  try {
    state.quick = await api.quickAbility(state.quick.request_id, abilityKey);
    syncQuickScreen();
    if (abilityKey !== "skip") showEffect("ability");
    scheduleQuickPoll();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "Ability ثبت نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function submitQuickStat(stat: StatKey): Promise<void> {
  if (!state.quick || state.loading) return;
  state.loading = true;
  render();
  try {
    state.quick = await api.quickStat(state.quick.request_id, stat);
    syncQuickScreen();
    haptic(state.quick.report?.winner_id === state.quick.user_id ? "success" : "medium");
    scheduleQuickPoll();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "ویژگی ثبت نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function cancelQuick(): Promise<void> {
  stopQuickPolling();
  if (state.quick?.status === "waiting") {
    try { state.quick = await api.cancelQuick(state.quick.request_id); } catch { /* It may already be accepted. */ }
  }
  state.quick = undefined;
  state.selected = undefined;
  state.screen = "lobby";
  render();
}

function stopThreePolling(): void {
  if (threePollTimer !== undefined) window.clearTimeout(threePollTimer);
  threePollTimer = undefined;
}

function rememberThree(): void {
  try {
    if (state.three && !["expired", "cancelled", "completed"].includes(state.three.status)) localStorage.setItem(threeStorageKey, state.three.request_id);
    else localStorage.removeItem(threeStorageKey);
  } catch { /* Storage is optional. */ }
}

function syncThreeScreen(): void {
  const match = state.three;
  if (!match) return;
  rememberThree();
  if (["waiting", "expired", "cancelled"].includes(match.status)) {
    state.screen = "threeWait";
  } else if (match.phase === "card_selection" && !match.my_card_locked) {
    state.playMode = "three";
    state.screen = "cards";
  } else if (match.phase === "completed") {
    const firstResult = state.screen !== "threeResult";
    if (firstResult && match.report?.winner_id === match.user_id && !match.report.is_tie) showEffect("victory");
    state.screen = "threeResult";
    if (firstResult) void refreshResultProfile();
    stopThreePolling();
  } else {
    state.screen = "threeMatch";
  }
}

function scheduleThreePoll(delay = 2200): void {
  stopThreePolling();
  if (accountRestrictedText) return;
  if (!state.three || ["expired", "cancelled", "completed"].includes(state.three.status)) return;
  threePollTimer = window.setTimeout(() => void pollThree(), delay);
}

async function pollThree(): Promise<void> {
  const requestId = state.three?.request_id;
  if (!requestId) return;
  if (state.loading) { scheduleThreePoll(900); return; }
  const mutationVersion = threeMutationVersion;
  try {
    const updated = await api.threeStatus(requestId);
    if (state.three?.request_id !== requestId || mutationVersion !== threeMutationVersion) return;
    if (state.loading) { scheduleThreePoll(900); return; }
    state.three = updated;
    await loadMatchCards("three");
    if (state.three !== updated || mutationVersion !== threeMutationVersion) return;
    syncThreeScreen();
    render();
    scheduleThreePoll();
  } catch (error) {
    showToast(error instanceof Error ? error.message : "وضعیت نبرد دریافت نشد");
    scheduleThreePoll(4000);
  }
}

async function beginThree(kind: "random" | "invite"): Promise<void> {
  state.resultProfile = undefined;
  threeAbilityMenuOpen = false;
  state.loading = true; state.playMode = "three"; render();
  try {
    state.three = kind === "random" ? await api.threeMatchmaking() : await api.createThreeInvite();
    state.selected = undefined;
    await loadMatchCards("three");
    syncThreeScreen(); scheduleThreePoll(900);
  } catch (error) { showToast(error instanceof Error ? error.message : "ساخت درخواست ممکن نشد"); }
  finally { state.loading = false; render(); }
}

async function acceptThree(): Promise<void> {
  if (!state.incomingThreeInvite) return;
  threeAbilityMenuOpen = false;
  state.loading = true; render();
  try {
    state.three = await api.acceptThreeInvite(state.incomingThreeInvite);
    state.incomingThreeInvite = undefined; state.playMode = "three";
    await loadMatchCards("three"); syncThreeScreen(); scheduleThreePoll();
  } catch (error) { showToast(error instanceof Error ? error.message : "پذیرش دعوت ممکن نشد"); }
  finally { state.loading = false; render(); }
}

async function submitThreeCard(): Promise<void> {
  if (!state.three || !state.selected || state.loading) return;
  threeMutationVersion++;
  state.loading = true; render();
  try {
    state.three = await api.threeCard(state.three.request_id, state.selected.card_id);
    syncThreeScreen(); scheduleThreePoll(); haptic("success");
  } catch (error) { showToast(error instanceof Error ? error.message : "کارت ثبت نشد"); }
  finally { state.loading = false; render(); }
}

async function submitThreeStat(stat: StatKey): Promise<void> {
  if (!state.three || state.loading) return;
  threeMutationVersion++;
  state.loading = true; render();
  try {
    state.three = await api.threeStat(state.three.request_id, stat);
    syncThreeScreen(); scheduleThreePoll(); haptic("medium");
  } catch (error) { showToast(error instanceof Error ? error.message : "ویژگی ثبت نشد"); }
  finally { state.loading = false; render(); }
}

async function submitThreeAbility(abilityKey: string): Promise<void> {
  const match = state.three;
  if (!match || state.loading || match.my_ability_used || match.my_stat_locked || match.phase !== "stat_selection" || !match.round) return;
  threeMutationVersion++;
  stopThreePolling();
  state.loading = true; render();
  try {
    state.three = await api.threeAbility(match.request_id, abilityKey, match.round);
    syncThreeScreen(); haptic("success"); showEffect("ability"); showToast("ابیلیتی استفاده شد؛ حالا ویژگی را انتخاب کن", "success");
  } catch (error) { showToast(error instanceof Error ? error.message : "ابیلیتی ثبت نشد"); }
  finally { state.loading = false; render(); scheduleThreePoll(900); }
}

async function cancelThree(): Promise<void> {
  stopThreePolling();
  if (state.three?.status === "waiting") {
    try { state.three = await api.cancelThree(state.three.request_id); }
    catch {
      try { state.three = await api.threeStatus(state.three.request_id); }
      catch { /* An expired request will be cleared below. */ }
    }
  }
  if (state.three?.status === "active" || state.three?.status === "accepted") rememberThree();
  else { state.three = undefined; rememberThree(); }
  state.selected = undefined;
  state.screen = "lobby"; render();
}

async function openThreeMenu(): Promise<void> {
  stopThreePolling();
  state.incomingThreeInvite = undefined;
  let pending: string | null = null;
  try { pending = localStorage.getItem(threeStorageKey); } catch { /* Optional storage. */ }
  if (pending) {
    try {
      state.three = await api.threeStatus(pending);
      await loadMatchCards("three");
      if (!["expired", "cancelled", "completed"].includes(state.three.status)) {
        syncThreeScreen(); render(); scheduleThreePoll(); return;
      }
    } catch { /* An old request may no longer exist. */ }
    try { localStorage.removeItem(threeStorageKey); } catch { /* Optional storage. */ }
  }
  state.three = undefined; state.playMode = "three"; state.screen = "threeMenu";
  render();
}

async function shareInvite(url: string): Promise<void> {
  try {
    const canShare = typeof navigator.share === "function";
    if (canShare) await navigator.share({ title: "دعوت به TelBattle", text: url.includes("three_invite=") ? "بیا نبرد سه‌راندی بازی کنیم" : "بیا با هم Quick بازی کنیم", url });
    else await navigator.clipboard.writeText(url);
    showToast(canShare ? "دعوت آماده ارسال است" : "لینک دعوت کپی شد", "info");
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") return;
    showToast("کپی لینک ممکن نشد");
  }
}

async function startFight(): Promise<void> {
  state.resultProfile = undefined;
  if (!state.selected) return;
  state.loading = true;
  render();
  try {
    state.fight = await api.start(state.selected.card_id, state.difficulty);
    threeAbilityMenuOpen = false;
    state.lastRound = undefined;
    state.screen = "battle";
    haptic("medium");
  } catch (error) {
    showToast(error instanceof Error ? error.message : "شروع نبرد ممکن نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function playStat(stat: StatKey): Promise<void> {
  if (!state.fight || state.loading || state.lastRound?.game_over) return;
  state.loading = true;
  render();
  try {
    const result = await api.round(state.fight.fight_id, stat);
    state.lastRound = result;
    if (result.fight) state.fight = result.fight;
    else state.fight = { ...state.fight, current_round: result.next_round, available_stats: result.available_stats };
    haptic(result.round_winner === "player" ? "success" : "medium");
    if (result.game_over) {
      if (result.final_result?.winner === "player") showEffect("victory");
      state.screen = "result";
      void refreshResultProfile();
    }
  } catch (error) {
    showToast(error instanceof Error ? error.message : "حرکت ثبت نشد");
  } finally {
    state.loading = false;
    render();
  }
}

async function submitSoloAbility(abilityKey: string): Promise<void> {
  if (!state.fight || state.loading || state.fight.my_ability_used || state.lastRound?.game_over) return;
  state.loading = true;
  render();
  try {
    state.fight = await api.soloAbility(state.fight.fight_id, abilityKey, state.fight.current_round);
    haptic("success");
    showEffect("ability");
    showToast("ابیلیتی استفاده شد؛ حالا ویژگی را انتخاب کن.", "success");
  } catch (error) {
    showToast(error instanceof Error ? error.message : "ابیلیتی ثبت نشد");
    // A lost response may follow a successful server commit. Re-read before retry.
    try { state.fight = await api.soloStatus(state.fight.fight_id); }
    catch { /* A later retry is still guarded by the server transaction. */ }
  } finally {
    state.loading = false;
    render();
  }
}

ui.addEventListener('error', event => {
  const img = event.target;
  if (!(img instanceof HTMLImageElement)) return;
  if (img.classList.contains('avatar-head') || img.classList.contains('avatar-legacy')) {
    const fallback = document.createElement('span'); fallback.className = 'avatar-head-fallback'; fallback.textContent = '●'; img.replaceWith(fallback);
  } else if (img.classList.contains('avatar-hud-img')) {
    img.replaceWith(document.createTextNode((state.profile?.first_name || 'T').slice(0,1)));
  } else if (img.classList.contains('avatar-bg') || img.classList.contains('avatar-frame')) img.hidden = true;
}, true);

async function changeProfileCard(remove: boolean): Promise<void> {
  const card = remove ? state.profile?.profile_card : state.detailCard;
  if (!card || state.loading) return;
  state.loading = true;
  render();
  try {
    state.profile = (await api.profileCard(card.card_id, card.rarity, remove)).profile;
    showToast(remove ? 'کارت از پروفایل برداشته شد' : 'کارت منتخب به پروفایل اضافه شد');
  } catch (error) {
    showToast(error instanceof Error ? error.message : 'تغییر کارت منتخب انجام نشد');
  } finally {
    state.loading = false;
    render();
  }
}

async function selectRareCopy(serial:number,showcase=false):Promise<void> {
  if(state.loading||!state.detailCard)return;
  state.loading=true;render();
  try {
    const result=await api.rareSelection(state.detailCard.card_id,serial,showcase);
    state.detailCard=result.card;state.profile=result.profile;
    if(state.collection)state.collection.cards=state.collection.cards.map(card=>card.card_id===result.card.card_id?{...card,...result.card}:card);
    state.cards=state.cards.map(card=>card.card_id===result.card.card_id?{...card,...result.card}:card);
    showToast(showcase?'به کلکسیون کمیاب اضافه شد':'نسخهٔ نمایشی تغییر کرد','success');
  } catch(error){showToast(error instanceof Error?error.message:'نسخه انتخاب نشد');}
  finally{state.loading=false;render();}
}

let rareProofBusy=false;
async function clearRareShowcase(code?:string):Promise<void>{
  if(state.loading)return;state.loading=true;render();
  try{state.profile=(await api.rareShowcaseClear(code)).profile;if(state.detailCard?.rare_instance&&(!code||state.detailCard.rare_instance.proof_code===code))state.detailCard.rare_instance.featured=false;showToast('از کلکسیون کمیاب برداشته شد','success');}
  catch(error){showToast(error instanceof Error?error.message:'درخواست انجام نشد');}
  finally{state.loading=false;render();}
}
async function showRareProof(code:string):Promise<void> {
  if(rareProofBusy)return;rareProofBusy=true;
  try {
    const value=await api.rareVerify(code);
    const dialog=document.createElement('dialog');dialog.className='rare-proof-dialog glass-panel';
    const title=document.createElement('h2');title.textContent=value.name+' #'+value.serial;
    const owner=document.createElement('p');owner.textContent='مالک فعلی: '+value.owner_name;
    const supply=document.createElement('p');supply.textContent='تعداد کل کارت‌ها: '+(value.supply?.toLocaleString('fa-IR')??'—');
    const badge=document.createElement('div');badge.innerHTML=rareEditionBadge(value.serial);
    const close=document.createElement('button');close.className='secondary-button';close.textContent='بستن';close.onclick=()=>dialog.close();
    dialog.append(title,badge,owner,supply,close);dialog.addEventListener('close',()=>dialog.remove(),{once:true});document.body.append(dialog);dialog.showModal();
  } catch(error){showToast(error instanceof Error?error.message:'نسخه پیدا نشد');}
  finally{rareProofBusy=false;}
}

ui.addEventListener("click", (event) => {
  const button = (event.target as HTMLElement).closest<HTMLElement>("[data-action]");
  if (!button || button.hasAttribute("disabled")) return;
  const action = button.dataset.action;
  if (action === 'profile-card-pin' || action === 'profile-card-remove') void changeProfileCard(action === 'profile-card-remove');
  if(action==='rare-pin'&&state.detailCard?.rare_instance)void selectRareCopy(state.detailCard.rare_instance.serial,true);
  if(action==='rare-proof')void showRareProof(button.dataset.value||'');
  if(action==='rare-unpin')void clearRareShowcase(button.dataset.value);
  if (action === 'open-avatars') void openAvatars();
  if (action === 'retry-avatars') void openAvatars(state.avatarShop, state.avatarTab);
  if (action === 'avatar-shop') void openAvatars(true,button.dataset.kind === 'background' ? 'background' : 'frame');
  if (action === 'avatar-tab') {
    if(button.dataset.value==='arenas')void loadArenaGallery();
    else {state.avatarTab=button.dataset.value as typeof state.avatarTab; render();}
  }
  if (action === 'arena-detail') void showArenaDetail(Number(button.dataset.index));
  if (action === 'arena-list') {state.arenaDetail=undefined;render();}
  if (action === 'arena-use' && state.arenaDetail && state.avatars) {
    const profile=state.avatarDraft?.slot==='profile'?state.avatarDraft:state.avatars.selections.profile;
    state.avatarDraft={...profile,background:state.arenaDetail};
    state.avatarTab='background';
    state.arenaDetail=undefined;
    render();
    ui.querySelector('.avatar-preview')?.scrollIntoView({block:'center'});
  }
  if (action === 'avatar-face' && state.avatarDraft && state.avatars) {
    const face = state.avatars.faces[Number(button.dataset.index)];
    if (face) state.avatarDraft.face = face; render();
  }
  if (action === 'avatar-try' && state.avatarDraft && state.avatars) {
    const item = state.avatars.items.find(item => item.item_id === button.dataset.id);
    if (item) state.avatarDraft[item.kind] = item; render();
  }
  if (action === 'avatar-save') void saveAvatar();
  if (action === "solo-ability") void submitSoloAbility(button.dataset.value || "");
  haptic();
  if (action === "onboarding-skip") { finishOnboarding(); return; }
  if (action === "onboarding-back") {
    state.onboardingStep = Math.max(0, state.onboardingStep - 1);
    render();
    return;
  }
  if (action === "onboarding-next") {
    if (state.onboardingStep >= onboardingSlides.length - 1) finishOnboarding();
    else { state.onboardingStep += 1; render(); }
    return;
  }
  if (action === "enter-arena") void enterArena();
  if (action === "retry-profile") void retryProfile();
  if (action === "open-profile") void openProfileHub();
  if (action === "open-collection") void openCollection();
  if (action === "card-detail") void openCardDetail(button.dataset.id || "");
  if (action === "card-detail-section" && !state.loading) {
    const section = button.dataset.value;
    if (section === 'details' || section === 'forms' || section === 'upgrade') {
      state.cardDetailSection = section;
      state.pendingUpgrade = undefined; state.pendingCopyFusion = undefined; state.pendingSale = undefined;
      render();
    }
  }
  if (action === "close-card-detail" && !state.loading) { state.detailCard = undefined; state.pendingSale = undefined; state.upgradeRewardCard = undefined; state.pendingUpgrade = undefined; state.pendingCopyFusion = undefined; render(); }
  if (action === "preview-upgrade") void previewUpgrade();
  if (action === "cancel-upgrade") { state.pendingUpgrade = undefined; render(); }
  if (action === "confirm-upgrade") void confirmUpgrade();
  if (action === "activate-card-form") void activateCardForm(button.dataset.value || "");
  if (action === "ask-copy-fusion" && state.detailCard) void askCopyFusion(button.dataset.value as "epic" | "legend");
  if (action === "cancel-copy-fusion") { state.pendingCopyFusion = undefined; render(); }
  if (action === "confirm-copy-fusion") void confirmCopyFusion();
  if (action === "collection-page") void loadCollection(Number(button.dataset.page || 1));
  if (action === "hub-game") { state.screen = "lobby"; state.detailCard = undefined; refreshFeaturedCards(); render(); }
  if (action === "hub-decks") void openDecks();
  if (action === "new-deck") editDeck();
  if (action === "edit-deck") editDeck(button.dataset.id);
  if (action === "close-deck-editor") { state.deckEditor = undefined; render(); }
  if (action === "toggle-deck-card" && state.deckEditor) {
    const cardId = button.dataset.id || "";
    const selected = state.deckEditor.cardIds.includes(cardId);
    state.deckEditor.cardIds = selected ? state.deckEditor.cardIds.filter((id) => id !== cardId) : state.deckEditor.cardIds.length < 4 ? [...state.deckEditor.cardIds, cardId] : state.deckEditor.cardIds;
    if (!selected && state.deckEditor.cardIds.length === 4 && !state.deckEditor.cardIds.includes(cardId)) showToast("هر دک فقط چهار کارت دارد");
    render();
  }
  if (action === "save-deck") void saveDeck();
  if (action === "ask-delete-deck") { state.deleteDeckId = button.dataset.id; render(); }
  if (action === "cancel-delete-deck") { state.deleteDeckId = undefined; render(); }
  if (action === "confirm-delete-deck") void confirmDeleteDeck();
  if (action === "open-achievements") void openAchievements();
  if (action === "claim-achievement") void achievementAction('claim',button.dataset.id || '');
  if (action === "select-medal") void achievementAction('select',button.dataset.id || null);
  if (action === "hub-progress") void openProgress();
  if (action === "claim-daily") void claimDaily();
  if (action === "claim-mission") void claimMission(button.dataset.id || "");
  if (action === "open-skins") void openSkins(button.dataset.id || "");
  if (action === "close-skins") { state.skinPanel = undefined; render(); }
  if (action === "purchase-skin") void mutateSkin(button.dataset.card || "", button.dataset.id || "", true);
  if (action === "activate-skin") void mutateSkin(button.dataset.card || "", button.dataset.id || "");
  if (action === "activate-default-skin") void mutateSkin(button.dataset.card || "", null);
  if (action === "hub-shop") void openShop();
  if(action==='shop-order'&&state.shopCatalog){state.shopSection=button.dataset.value==='custom'?'custom':'coins';state.selectedCoinPackage=undefined;render();}
  if(action==='shop-package'){state.selectedCoinPackage=button.dataset.value||undefined;render();}
  if(action==='shop-items'){state.shopSection=undefined;state.selectedCoinPackage=undefined;render();}
  if (action === "v2-quote" && !state.loading) void quoteEconomy(button.dataset.value || "");
  if (action === "v2-buy") void purchaseEconomy();
  if (action === "v2-cancel") { state.shopQuote = undefined; state.shopQuoteItem = undefined; render(); }
  if (action === "v2-silver") void silverClaim();
  if (action === "preview-sell") void previewSale(button.dataset.value || "");
  if (action === "confirm-sell") void confirmSale();
  if (action === "cancel-sell") { state.pendingSale = undefined; render(); }
  if (action === "fusion-target") { state.fusion = { target: button.dataset.value as "epic" | "legend", cardIds: [] }; render(); }
  if (action === "toggle-fusion-card") {
    const cardId = button.dataset.id || ""; const selected = state.fusion.cardIds.includes(cardId);
    state.fusion.cardIds = selected ? state.fusion.cardIds.filter((id) => id !== cardId) : state.fusion.cardIds.length < 3 ? [...state.fusion.cardIds, cardId] : state.fusion.cardIds;
    if (state.fusion.retainedId && !state.fusion.cardIds.includes(state.fusion.retainedId)) state.fusion.retainedId = undefined;
    render();
  }
  if (action === "retain-fusion-card") { state.fusion.retainedId = button.dataset.id; render(); }
  if (action === "preview-fusion") void previewFusion();
  if (action === "cancel-fusion") { state.fusion.preview = undefined; render(); }
  if (action === "execute-fusion") void executeFusion();
  if (action === "quick-friendly") { friendlySelected=!friendlySelected; render(); }
  if (action === "enter-quick") { api.customSettings().then(value=>{customSettings=value;render();}).catch(()=>{customSettings={quick_friendly_enabled:false};}); friendlySelected=false; stopQuickPolling(); state.quick = undefined; state.incomingInvite = undefined; state.screen = "quickMenu"; render(); }
  if (action === "enter-three") void openThreeMenu();
  if (action === "three-random") void beginThree("random");
  if (action === "three-invite") void beginThree("invite");
  if (action === "accept-three") void acceptThree();
  if (action === "dismiss-three") { state.incomingThreeInvite = undefined; state.screen = "lobby"; render(); }
  if (action === "cancel-three") void cancelThree();
  if (action === "share-three") void shareInvite(button.dataset.url || "");
  if (action === "quick-random") void beginQuick("random");
  if (action === "quick-invite") void beginQuick("invite");
  if (action === "accept-invite") void acceptInvite();
  if (action === "dismiss-invite") { state.incomingInvite = undefined; state.screen = "lobby"; render(); }
  if (action === "cancel-quick") void cancelQuick();
  if (action === "share-invite") void shareInvite(button.dataset.url || "");
  if (action === "back") {
    if (state.playMode === "quick") void cancelQuick();
    else if (state.playMode === "three") void cancelThree();
    else { state.screen = "lobby"; state.selected = undefined; render(); }
  }
  if (action === "home") {
    stopQuickPolling();
    stopThreePolling();
    state.screen = "lobby";
    state.quick = undefined;
    state.three = undefined;
    state.selected = undefined;
    render();
    void refreshProfile().then(render).catch(() => undefined);
  }
  if (action === "difficulty") { state.difficulty = button.dataset.value as Difficulty; render(); }
  if (action === "select-card") { state.selected = state.cards.find((card) => card.card_id === button.dataset.id); render(); }
  if (action === "start") { if (state.playMode === "quick") void submitQuickCard(); else if (state.playMode === "three") void submitThreeCard(); else void startFight(); }
  if (action === "quick-ability") void submitQuickAbility(button.dataset.value || "skip");
  if (action === "three-ability") void submitThreeAbility(button.dataset.value || "");
  if (action === "quick-stat") void submitQuickStat(button.dataset.value as StatKey);
  if (action === "three-stat") void submitThreeStat(button.dataset.value as StatKey);
  if (action === "stat") void playStat(button.dataset.value as StatKey);
  if (action === "again") { state.screen = "cards"; state.lastRound = undefined; render(); }
});

let collectionSearchTimer: number | undefined;
ui.addEventListener("input", (event) => {
  const input = event.target as HTMLInputElement;
  if (input.id === "deck-name" && state.deckEditor) { state.deckEditor.name = input.value; return; }
  if (input.id !== "collection-query") return;
  state.collectionQuery = input.value;
  if (collectionSearchTimer !== undefined) window.clearTimeout(collectionSearchTimer);
  collectionSearchTimer = window.setTimeout(() => void loadCollection(1), 320);
});

ui.addEventListener("change", (event) => {
  const select = event.target as HTMLSelectElement;
  if(select.id==='rare-copy')void selectRareCopy(Number(select.value));
  if (select.id === 'avatar-slot' && state.avatars) { state.avatarDraft = {...state.avatars.selections[select.value as AvatarAppearance['slot']]}; state.shopQuote = undefined; render(); }
  if (select.id === 'avatar-inherit' && state.avatarDraft) { state.avatarDraft.inherit_profile = (event.target as HTMLInputElement).checked; render(); }
  if (select.id === "collection-rarity") {
    state.collectionRarity = select.value;
    void loadCollection(1);
  }
  if (select.id === "collection-sort") {
    state.collectionSort = select.value;
    void loadCollection(1);
  }
});

async function boot(): Promise<void> {
  const tg = window.Telegram?.WebApp;
  tg?.ready();
  tg?.expand();
  tg?.setHeaderColor?.("#131714");
  tg?.setBackgroundColor?.("#131714");
  const params = new URLSearchParams(location.search);
  state.incomingInvite = params.get("invite") || undefined;
  state.incomingThreeInvite = params.get("three_invite") || undefined;
  render();
  try {
    await refreshProfile();
    observeActivity();
  } catch {
    // The lobby remains usable and renders a visible retryable auth error.
  }
  if (state.incomingInvite) {
    try { state.incomingInviteInfo = await api.quickInviteInfo(state.incomingInvite); }
    catch (error) { showToast(error instanceof Error ? error.message : 'دعوت پیدا نشد'); }
  }
  if (state.incomingThreeInvite) state.screen = "threeMenu";
  else if (state.incomingInvite) state.screen = "quickMenu";
  else state.screen = onboardingSeen() ? "lobby" : "onboarding";
  render();
  if (!state.incomingInvite && !state.incomingThreeInvite && params.get('avatar') === '1') {
    const category = params.get('avatar_shop');
    await openAvatars(category === 'frame' || category === 'background',category === 'frame' || category === 'background' ? category : 'face'); return;
  }
  if (!state.incomingInvite && !state.incomingThreeInvite && state.profileStatus === "ready") {
    let pending: string | null = null;
    try { pending = localStorage.getItem(threeStorageKey); } catch { /* Optional storage. */ }
    if (pending) {
      try {
        state.three = await api.threeStatus(pending);
        await loadMatchCards("three");
        syncThreeScreen(); render(); scheduleThreePoll();
      } catch { try { localStorage.removeItem(threeStorageKey); } catch { /* Optional storage. */ } }
    }
  }
}

void boot();
