// ── Match ─────────────────────────────────────────────────────────────────────

export interface SourcePrediction {
    source: string;
    home: number;
    away: number;
}

export interface Match {
    match_id: string;
    datetime: string | null;
    home: string;
    away: string;
    sources: number;
    cons_home: number; cons_draw: number; cons_away: number;
    cons_over_25: number; cons_under_25: number;
    cons_btts_yes: number; cons_btts_no: number;
    cons_over_05: number; cons_under_05: number;
    cons_over_15: number; cons_under_15: number;
    cons_over_35: number; cons_under_35: number;
    cons_over_45: number; cons_under_45: number;
    cons_dc_1x: number; cons_dc_12: number; cons_dc_x2: number;
    odds_home: number; odds_draw: number; odds_away: number;
    odds_over_25: number; odds_under_25: number;
    odds_btts_yes: number; odds_btts_no: number;
    odds_over_05: number; odds_under_05: number;
    odds_over_15: number; odds_under_15: number;
    odds_over_35: number; odds_under_35: number;
    odds_over_45: number; odds_under_45: number;
    odds_dc_1x: number; odds_dc_12: number; odds_dc_x2: number;
    result_url: string | null;
    league: string | null;
    scores?: SourcePrediction[];  // Per-source score predictions for source reliability tracking
}

export interface MatchesPage {
    total: number; page: number; page_size: number; total_pages: number;
    matches: Match[];
}

// ── Odds Movement ─────────────────────────────────────────────────────────────

export type OddsMovementDirection = 'up' | 'down' | 'stable' | null;

export type OddsMovementSummary = Partial<Record<string, OddsMovementDirection>>;

export interface MarketMovementDetail {
    direction: OddsMovementDirection;
    change_pct: number;
    significant: boolean;
}

export type OddsMovementDetails = Partial<Record<string, MarketMovementDetail | null>>;

// ── Builder ───────────────────────────────────────────────────────────────────

// ALL_MARKETS is now exported from config/marketConfig.ts
// Re-export here for backward compatibility
export { ALL_MARKETS } from '../config/marketConfig';

export interface BuilderConfig {
    target_odds: number;
    target_legs: number;
    max_legs_overflow: number | null;
    consensus_floor: number;
    min_leg_odds: number;
    included_markets: string[] | null;
    included_leagues: string[] | null;
    tolerance_factor: number | null;
    stop_threshold: number | null;
    min_legs_fill_ratio: number | null;
    quality_vs_balance: number;   // 0-1
    consensus_vs_sources: number; // 0-1
    date_from: string | null;
    date_to: string | null;
    excluded_sources: string[] | null;
    // Advanced
    consensus_shrinkage_k: number | null;
    min_source_edge: number | null;
    max_leg_odds: number;
    tol_lower: number | null;
    tol_upper: number | null;
    balance_decay: 'linear' | 'gaussian';
    min_pick_quality: number | null;
    odds_movement_weight: number | null;
    odds_movement_strength_min: number | null;
}

export interface CandidateLeg {
    match_name: string;
    datetime: string | null;
    market: string;
    market_type: string;
    consensus: number;
    odds: number;
    result_url: string | null;
    league?: string | null;
    sources: number;
    tier: number;
    score: number;
    quality?: number;
    odds_movement_direction?: OddsMovementDirection;
    odds_movement_strength?: number;
    predictions: SourcePrediction[];
}

export interface SourcePrediction {
    source: string;
    home: number;
    away: number;
}

export interface PreviewResult {
    legs: CandidateLeg[];
    total_odds: number;
    pending_urls: string[];
}

// ── Profiles ──────────────────────────────────────────────────────────────────

export interface Profile {
    target_odds: number; target_legs: number;
    max_legs_overflow: number | null;
    order?: number | string | null;
    consensus_floor: number; min_leg_odds: number;
    included_markets: string[] | null;
    included_leagues: string[] | null;
    excluded_sources: string[] | null;
    tolerance_factor: number | null; stop_threshold: number | null;
    min_legs_fill_ratio: number | null; quality_vs_balance: number; consensus_vs_sources: number;
    // Stake defaults live on disk (Services-owned); a builder save never sends them.
    units?: number;
    target_payout?: number | null;
    // Scheduling moved to the Services page; the Smart
    // Builder no longer writes it, so profiles read from disk may omit it.
    run_daily_count?: number;
    date_from?: null; date_to?: null; excluded_urls?: null;
    // Advanced
    consensus_shrinkage_k: number | null;
    min_source_edge: number | null;
    max_leg_odds: number;
    tol_lower: number | null;
    tol_upper: number | null;
    balance_decay: 'linear' | 'gaussian';
    min_pick_quality: number | null;
    odds_movement_weight: number | null;
    odds_movement_strength_min: number | null;
    /** Legacy persisted switch; Services now derives it from the threshold. */
    cash_out?: boolean;
    cash_out_threshold?: number;
}

export type ProfilesMap = Record<string, Profile>;

// ── Slips ─────────────────────────────────────────────────────────────────────

export interface ManualLegIn {
    match_name: string;
    market: string;
    market_type: string;
    odds: number;
    result_url: string;
    datetime: string;  // ISO format datetime, required
    consensus: number;  // 0-100 percentage
    sources: number;  // number of sources
    league?: string | null;
    odds_movement_direction?: OddsMovementDirection;
    odds_movement_strength?: number;
    predictions?: SourcePrediction[];  // Per-source predictions for source reliability tracking
}

export interface LegOddsSnapshot {
    ts: string;
    [market: string]: string | number;
}

export interface BetLeg {
    leg_id?: number | null;
    match_name: string; datetime: string | null;
    market: string; market_type: string | null;
    odds: number; status: string; result_url: string | null;
    league: string | null;
    predictions: SourcePrediction[];
    final_score: string | null;
    live_odds?: number | null;
    odds_history?: LegOddsSnapshot[];
}

export interface BetSlip {
    slip_id: number; date_generated: string; profile: string;
    total_odds: number; units: number; slip_status: string; legs: BetLeg[];
    cashout_return?: number | null;
    cashout_at?: string | null;
    cashout_value?: number | null;
    estimated_chance?: number | null;
    net_profit?: number;  // Optional: calculated on backend for settled slips, or client-side
}

export interface SlipsPage {
    slips: BetSlip[];
    profiles: string[];
    page: number;
    page_size: number;
    total: number;
    total_pages: number;
}

export interface SlipDailyPnl {
    date: string;
    slips: number;
    wins: number;
    losses: number;
    net_profit: number;
}

export interface SlipCalendarData {
    days: SlipDailyPnl[];
}

export interface SlipStats {
    total_settled: number; total_won_count: number;
    total_decided_count?: number; total_cashed_out_count?: number;
    win_rate: number; implied_win_rate: number; edge: number;
    total_units_bet: number; gross_return: number;
    net_profit: number; roi_percentage: number;
    initial_bankroll?: number | null; bankroll?: number | null;
    avg_odds: number; avg_units: number; units_std: number;
    pending_count: number; sharpe_ratio: number | null;
    kelly_suggested_units: number;
    edge_trend: string;
    recent_edge_value: number;
    // New advanced metrics
    biggest_win_units: number | null;
    biggest_loss_units: number | null;
    best_day_pnl: number | null;  // Best single day P&L
    worst_day_pnl: number | null; // Worst single day P&L
    current_streak: number;
    longest_win_streak: number;
    longest_loss_streak: number;
    profit_factor: number;
    open_exposure?: number;
}

export type LiveData = Record<string, { score: string; minute: string; live_odds?: number | null }>;

// ── Analytics ─────────────────────────────────────────────────────────────────

export interface HistoryRecord {
    date: string; slips_count: number; units_bet: number;
    net_profit: number; cumulative_profit: number; cumulative_bet: number;
    roi_percentage: number; win_rate: number;
    bankroll?: number | null;
}

export interface MarketAccuracy {
    market: string; won: number; lost: number; total: number; accuracy: number;
}

export interface PnlByMarket {
    market: string; won: number; lost: number; net_profit: number;
}

export interface OddsDistBucket {
    range: string; count: number; wins: number; losses: number;
    win_rate: number; implied_win_rate: number; avg_odds: number; edge: number;
}

export interface CorrelationRecord {
    legs_count: number; total_odds: number; units: number;
    status: string; profit: number;
}

export interface ProfileScatterPoint {
    profile: string; avg_odds: number; win_rate: number;
    net_profit: number; volume: number; break_even_win_rate: number;
    decided?: number; won?: number; lost?: number; cashed_out?: number;
}

export interface MarketBreakdown {
    market: string; legs: number; won: number; lost: number;
    win_rate: number; implied_win_rate: number; edge: number;
    avg_odds: number; net_profit: number;
    clv_pct?: number | null;
}

export interface LeagueBreakdown {
    league: string; legs: number; won: number; lost: number;
    win_rate: number; implied_win_rate: number; edge: number;
    avg_odds: number; net_profit: number;
    clv_pct?: number | null;
}

export interface ClvBin {
    bin_start: number; bin_end: number; count: number;
}

export interface SourceBreakdownMarket {
    market: string;
    predictions: number;
    correct: number;
    accuracy: number;
}

export interface SourceBreakdown {
    source: string;
    total_predictions: number;
    correct_predictions: number;
    accuracy: number;
    score_mae: number;
    implied_win_rate?: number;
    edge?: number;
    avg_odds?: number;
    trust_score?: number;
    recency_weight?: number;
    latest_prediction_date?: string | null;
    clv_pct?: number | null;
    clv_legs?: number;
    markets: SourceBreakdownMarket[];
}

export interface SourceMarketCorrelation {
    sources: string[];
    markets: string[];
    matrix: Record<string, Record<string, { win_rate: number; edge: number; total: number }>>;
}

export interface AnalyticsInsight {
    id: string;
    priority: 'high' | 'medium' | 'watch';
    confidence: 'high' | 'medium' | 'low';
    direction: 'opportunity' | 'risk';
    edge: number;
    sample_size: number;
    win_rate: number;
    implied_win_rate: number;
    target: {
        section: 'market' | 'source' | 'league';
        market?: string;
        source?: string;
        league?: string;
    };
}

export interface RollingEdgePoint {
    date: string; rolling_edge: number; rolling_win_rate: number;
    rolling_implied: number; sample_size: number;
}

export interface DrawdownPoint {
    date: string; drawdown: number; peak: number; cumulative_profit: number;
}

export interface ReturnDistBin {
    range: string; range_end: string; count: number; is_positive: boolean;
}

export interface ReturnDistribution {
    bins: ReturnDistBin[]; mean: number; median: number;
}

export interface TimePatternItem {
    key: string; total: number; won: number; win_rate: number;
}

export interface AnalyticsData {
    history: HistoryRecord[];
    market_accuracy: MarketAccuracy[];
    pnl_by_market: PnlByMarket[];
    odds_distribution: OddsDistBucket[];
    correlation: CorrelationRecord[];
    profile_scatter: ProfileScatterPoint[];
    stats: SlipStats;
    profiles: string[];
    market_breakdown: MarketBreakdown[];
    league_breakdown: LeagueBreakdown[];
    rolling_edge: RollingEdgePoint[];
    drawdown: DrawdownPoint[];
    return_distribution: ReturnDistribution | null;
    time_patterns: { day_of_week: TimePatternItem[]; hour: TimePatternItem[] } | null;
    correlation_matrix?: {
        leagues: string[];
        markets: string[];
        matrix: Record<string, Record<string, { win_rate: number; edge: number; total: number }>>;
    };
    source_breakdown?: SourceBreakdown[];
    source_market_correlation?: SourceMarketCorrelation;
    insights?: AnalyticsInsight[];
    clv_distribution?: ClvBin[];
}

// ── Services ──────────────────────────────────────────────────────────────────

/** Per-profile auto-generation schedule. Position drives the order
 * in which the generator builds slips — the most important profile first. */
export type StakeMode = 'units' | 'payout';
export type RunStatus = 'ok' | 'failed' | 'running' | null;

export interface ProfileSchedule {
    name: string;
    auto_generate: boolean;
    /** null when the profile has no window of its own — never a fabricated default. */
    generate_hour: number | null;
    generate_minute: number | null;
    units: number | null;
    target_payout: number | null;
    /** Which stake input is active — persisted server-side; BOTH values are always kept on disk. */
    stake_mode?: StakeMode;
    run_daily_count: number;
    order: number;
    /** Automatic cash-out threshold; 100 disables automatic cash-out. */
    cash_out_threshold: number;
    /** ISO UTC of the last successful generation, or null when never generated. */
    last_generated_at?: string | null;
    /** ISO UTC of the next scheduled run (server-computed), null when auto is off. */
    next_run_at?: string | null;
    /** Status of the last run: ok / failed / running / null. */
    last_run_status?: RunStatus;
    /** Optional error message from a failed run. */
    last_run_error?: string | null;
}

export interface ServiceInfo {
    name: string; description: string;
    enabled: boolean; alive: boolean;
    hour: number | null;
    minute: number | null;
    interval_seconds: number | null;
    next_run: string | null;
    last_time_generated?: string | null;
}

export interface ServicesData {
    services: Record<string, ServiceInfo>;
    server_time: string;
    /** Per-profile auto-generation schedule. The only scheduling
     * contract — there is no global generation time (user decision 2026-10-25). */
    profile_schedules?: ProfileSchedule[];
}

// ── WebSocket events ──────────────────────────────────────────────────────────

export type WsEventName =
    | 'matches_updated'
    | 'slips_updated'
    | 'validation_progress'
    | 'validation_completed'
    | 'generation_updated'
    | 'service_toggled'
    | 'pong';

export interface WsEvent {
    event: WsEventName;
    timestamp?: string;
    name?: string;
    enabled?: boolean;
    live_data?: LiveData;
    job_id?: string;
    checked?: number;
    total?: number;
    current_match?: string;
    settled?: number;
    live?: number;
    errors?: number;
    cancelled?: boolean;
    failed?: boolean;
}

export interface ValidationProgress {
    job_id: string;
    checked: number;
    total: number;
    current_match: string;
}

export interface ValidationCompletion {
    job_id: string;
    checked?: number;
    settled?: number;
    live?: number;
    errors?: number;
    cancelled?: boolean;
    failed?: boolean;
}

// ── Odds History ──────────────────────────────────────────────────────────────

export interface OddsSnapshot {
    timestamp: string;
    odds: Record<string, number | null>;
}

export interface OddsHistory {
    match_id: number;
    match_name: string;
    datetime: string;
    snapshots: OddsSnapshot[];
    movement: Record<string, OddsMovementDirection>;
}

// ── Config ──────────────────────────────────────────────────────────────────────

export interface SourcesConfig {
    sources: string[];
}
