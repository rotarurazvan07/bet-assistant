// BetComponents. ACTUAL divergences: BetPreview
// lives HERE (no separate file); empty text 'No matches meet the current
// criteria.'; NO loading skeleton; pendingUrls → 'In pending slip' strip;
// tier-2 legs → 'N out-of-band' badge; onExclude fires only with truthy
// result_url. Helpers: TierBadge, OddsMovementBadge, QualityIndicator,
// BetLegRow, SlipCard, SlipDetailModal.

import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { BetPreview, BetLegRow, SlipCard, SlipDetailModal } from '../BetComponents';
import { makeCandidateLeg, makeSlip, makeBetLeg } from '../../test/factories';


describe('BetPreview', () => {
    it('empty legs render nothing (SmartBuilder owns EmptyState)', () => {
        const { container } = render(<BetPreview legs={[]} pendingUrls={[]} onExclude={() => {}} totalOdds={0} />);
        expect(container).toBeEmptyDOMElement();
        expect(screen.queryByText('No matches meet the current criteria.')).not.toBeInTheDocument();
        expect(screen.queryByText('No legs generated')).not.toBeInTheDocument();
    });

    it('renders leg cards with parsed team names and market badge', () => {
        render(<BetPreview legs={[makeCandidateLeg({ match_name: 'Arsenal - Chelsea' })]} pendingUrls={[]} onExclude={() => {}} totalOdds={0} />);
        // parseTeamNames splits on ' - ' (dash format, not 'vs')
        expect(screen.getByText('Arsenal')).toBeInTheDocument();
        expect(screen.getByText('Chelsea')).toBeInTheDocument();
        expect(screen.getByText(/1 @1\.90/)).toBeInTheDocument();
    });

    it('highlights legs already in a pending slip (divergence: strip, not toast)', () => {
        render(
            <BetPreview legs={[makeCandidateLeg()]} pendingUrls={['https://example.com/match/1']} onExclude={() => {}} totalOdds={0} />,
        );
        expect(screen.getByText(/In pending slip/)).toBeInTheDocument();
    });

    it('shows out-of-band badge when tier-2 legs exist', () => {
        render(
            <BetPreview legs={[makeCandidateLeg({ tier: 2 })]} pendingUrls={[]} onExclude={() => {}} totalOdds={0} />,
        );
        expect(screen.getByText('1 out-of-band')).toBeInTheDocument();
        expect(screen.getByText('⚠ Drift')).toBeInTheDocument();
    });

    it('tier-1 legs show Balanced badge, no out-of-band warning', () => {
        render(<BetPreview legs={[makeCandidateLeg({ tier: 1 })]} pendingUrls={[]} onExclude={() => {}} totalOdds={0} />);
        expect(screen.getByText('Balanced')).toBeInTheDocument();
        expect(screen.queryByText(/out-of-band/)).not.toBeInTheDocument();
    });

    it('onExclude fires with result_url on exclude click', async () => {
        const user = userEvent.setup();
        const onExclude = vi.fn();
        render(<BetPreview legs={[makeCandidateLeg()]} pendingUrls={[]} onExclude={onExclude} totalOdds={0} />);
        await user.click(screen.getByText('✕'));
        expect(onExclude).toHaveBeenCalledWith('https://example.com/match/1');
    });

    it('exclude button renders but onExclude NOT fired when result_url empty (onClick guard pin)', async () => {
        const user = userEvent.setup();
        const onExclude = vi.fn();
        render(<BetPreview legs={[makeCandidateLeg({ result_url: '' })]} pendingUrls={[]} onExclude={onExclude} totalOdds={0} />);
        // source: onClick={() => leg.result_url && onExclude(leg.result_url)} — guard, not conditional render
        const btn = screen.getByText('✕').closest('button');
        expect(btn).not.toBeNull();
        await user.click(btn as HTMLElement);
        expect(onExclude).not.toHaveBeenCalled();
    });

    it('OddsMovementBadge: down + strength ≥ min → confirm badge with title', () => {
        render(
            <BetPreview
                legs={[makeCandidateLeg({ odds_movement_direction: 'down', odds_movement_strength: 0.08, tier: 1 })]}
                pendingUrls={[]}
                onExclude={() => {}}
                minStrength={0.05}
                totalOdds={0}
            />,
        );
        expect(screen.getByTitle(/Odds dropped 8\.0% — bookmaker confirms/)).toBeInTheDocument();
    });

    it('OddsMovementBadge: strength below minStrength → hidden', () => {
        render(
            <BetPreview
                legs={[makeCandidateLeg({ odds_movement_direction: 'down', odds_movement_strength: 0.02, tier: 1 })]}
                pendingUrls={[]}
                onExclude={() => {}}
                minStrength={0.05}
                totalOdds={0}
            />,
        );
        expect(screen.queryByTitle(/Odds dropped/)).not.toBeInTheDocument();
    });

    it('QualityIndicator renders score as percentage', () => {
        render(<BetPreview legs={[makeCandidateLeg({ score: 0.83 })]} pendingUrls={[]} onExclude={() => {}} totalOdds={0} />);
        expect(screen.getByText('83%')).toBeInTheDocument();
    });
});


describe('BetLegRow', () => {
    it('renders match name, date, league and market@odds badge', () => {
        render(<BetLegRow leg={makeBetLeg()} />);
        expect(screen.getByText('Arsenal vs Chelsea')).toBeInTheDocument();
        expect(screen.getByText(/1 @1\.90/)).toBeInTheDocument();
        expect(screen.getByText('England')).toBeInTheDocument();
    });

    it('result_url renders as link; absent renders as plain text', () => {
        const { unmount } = render(<BetLegRow leg={makeBetLeg()} />);
        expect(screen.getByRole('link', { name: /Arsenal vs Chelsea/ })).toHaveAttribute('href', 'https://example.com/match/1');
        unmount();
        render(<BetLegRow leg={makeBetLeg({ result_url: '' })} />);
        expect(screen.queryByRole('link')).not.toBeInTheDocument();
        expect(screen.getByText('Arsenal vs Chelsea')).toBeInTheDocument();
    });

    it('live data shows score + minute when leg is Live', () => {
        render(
            <BetLegRow
                leg={makeBetLeg({ status: 'Live' })}
                liveData={{ '1': { score: '2-1', minute: '67’' } }}
            />,
        );
        expect(screen.getByText('2-1')).toBeInTheDocument();
        expect(screen.getByText('67’')).toBeInTheDocument();
    });

    it('stacks entry odds, pick, and pulsing live odds inside the badge', () => {
        render(
            <BetLegRow
                leg={makeBetLeg({ status: 'Live', market: 'under_35', odds: 2.01 })}
                liveData={{ '1': { score: '0-0', minute: '47’', live_odds: 1.56 } }}
            />,
        );

        const pick = screen.getByText('U3.5');
        expect(pick).toHaveClass('text-xs', 'sm:text-sm');
        const entryOdds = screen.getByLabelText('Entry odds 2.01');
        expect(entryOdds).toHaveClass('text-xs', 'sm:text-sm');
        const liveOdds = screen.getByLabelText('Live odds 1.56');
        expect(liveOdds).toHaveTextContent('1.56');
        expect(liveOdds).toHaveClass('animate-pulse', 'text-xs', 'sm:text-sm');
        expect(liveOdds.getAttribute('style')).toContain('color: var(--live)');
        expect(screen.getByText('47’')).toHaveClass('text-[11px]', 'sm:text-[13px]');
        const badge = pick.parentElement;
        const oddsColumn = entryOdds.parentElement;
        expect(badge?.children[1]).toHaveClass('border-l');
        expect(oddsColumn?.children[1]).toHaveClass('h-px');
    });

    it('colors a live leg from its score even when another leg lost', () => {
        render(
            <BetLegRow
                leg={makeBetLeg({ status: 'Live', market: 'home' })}
                liveData={{ '1': { score: '2-1', minute: '67’' } }}
            />,
        );

        expect(screen.getByText(/1 @1\.90/).getAttribute('style')).toContain('border: 2px solid var(--potential-win)');
    });

    it('keeps live odds attached to each pick when multiple picks share a match', () => {
        render(
            <>
                <BetLegRow
                    leg={makeBetLeg({ leg_id: 1, status: 'Live', market: 'home', live_odds: 1.83 })}
                    liveData={{ '1': { score: '0:0', minute: '47’', live_odds: 1.83 }, '2': { score: '0:0', minute: '47’', live_odds: 3.09 } }}
                />
                <BetLegRow
                    leg={makeBetLeg({ leg_id: 2, status: 'Live', market: 'over_25', live_odds: 3.09 })}
                    liveData={{ '1': { score: '0:0', minute: '47’', live_odds: 1.83 }, '2': { score: '0:0', minute: '47’', live_odds: 3.09 } }}
                />
            </>,
        );

        expect(screen.getByLabelText('Live odds 1.83')).toBeInTheDocument();
        expect(screen.getByLabelText('Live odds 3.09')).toBeInTheDocument();
    });
});


describe('SlipCard', () => {
    it('renders header badges: date, profile, status', () => {
        render(<SlipCard slip={makeSlip()} />);
        expect(screen.getByText('2026-09-24')).toBeInTheDocument();
        expect(screen.getByText('low')).toBeInTheDocument();
        expect(screen.getByText('Pending')).toBeInTheDocument();
    });

    it('footer shows units @ total_odds', () => {
        render(<SlipCard slip={makeSlip()} />);
        expect(screen.getByText('1u')).toBeInTheDocument();
        expect(screen.getByText('@ 1.90')).toBeInTheDocument();
    });

    it('shows a status count summary for slip legs', () => {
        const slip = makeSlip({
            legs: [
                makeBetLeg({ status: 'Won' }),
                makeBetLeg({ status: 'Won', match_name: 'Match B' }),
                makeBetLeg({ status: 'Lost', match_name: 'Match C' }),
                makeBetLeg({ status: 'Live', match_name: 'Match D' }),
                makeBetLeg({ status: 'Pending', match_name: 'Match E' }),
            ],
        });
        render(<SlipCard slip={slip} />);

        const summary = screen.getByRole('group', { name: 'Leg status summary' });
        expect(summary).toHaveTextContent('2 won');
        expect(summary).toHaveTextContent('1 lost');
        expect(summary).toHaveTextContent('1 live');
        expect(summary).toHaveTextContent('1 pending');
        expect(screen.getByText('2 won')).toHaveStyle({ color: 'var(--win)' });
        expect(screen.getByText('1 pending')).toHaveStyle({ color: 'var(--pending)' });
    });

    it('hides zero live and pending counts without leaving empty items', () => {
        render(<SlipCard slip={makeSlip({
            legs: [
                makeBetLeg({ status: 'Won' }),
                makeBetLeg({ status: 'Lost', match_name: 'Match B' }),
            ],
        })} />);

        const summary = screen.getByRole('group', { name: 'Leg status summary' });
        expect(summary).toHaveTextContent('1 won');
        expect(summary).toHaveTextContent('1 lost');
        expect(summary).not.toHaveTextContent('live');
        expect(summary).not.toHaveTextContent('pending');
        expect(summary.children).toHaveLength(2);
    });

    it('omits estimated chance from the slip card and detail modal', () => {
        const slip = makeSlip({
            slip_status: 'Live',
            legs: [makeBetLeg({ status: 'Live', odds: 2, live_odds: 1.25 })],
        });
        render(
            <>
                <SlipCard slip={slip} onCashout={() => {}} />
                <SlipDetailModal slip={slip} onClose={() => {}} />
            </>,
        );

        expect(screen.queryByRole('progressbar', { name: 'Estimated chance' })).not.toBeInTheDocument();
    });

    it('delete button shows only for Pending slips with onDelete', async () => {
        const user = userEvent.setup();
        const onDelete = vi.fn();
        const { unmount } = render(<SlipCard slip={makeSlip()} onDelete={onDelete} />);
        const del = screen.getByTitle('Delete slip');
        await user.click(del);
        expect(onDelete).toHaveBeenCalledWith(1);
        unmount();
        render(<SlipCard slip={makeSlip({ slip_status: 'Won' })} onDelete={onDelete} />);
        expect(screen.queryByTitle('Delete slip')).not.toBeInTheDocument();
    });

    it('leg truncation: 3 non-live legs → shows 2 + Show Details (1 more)', () => {
        const slip = makeSlip({
            legs: [
                makeBetLeg({ match_name: 'Match C', datetime: '2026-09-25T14:00:00' }),
                makeBetLeg({ match_name: 'Match A', datetime: '2026-09-25T10:00:00' }),
                makeBetLeg({ match_name: 'Match B', datetime: '2026-09-25T12:00:00' }),
            ],
        });
        const { container } = render(<SlipCard slip={slip} onCardClick={() => {}} />);
        expect(screen.getByText('Match A')).toBeInTheDocument();
        expect(screen.getByText('Match B')).toBeInTheDocument();
        expect(screen.queryByText('Match C')).not.toBeInTheDocument();
        expect(screen.getByText(/Show Details \(1 more\)/)).toBeInTheDocument();
        expect(container.textContent!.indexOf('Match A')).toBeLessThan(container.textContent!.indexOf('Match B'));
    });

    it('live legs sort first and display when ≥2 live', () => {
        const slip = makeSlip({
            slip_status: 'Live',
            legs: [
                makeBetLeg({ match_name: 'Done A', status: 'Won', datetime: '2026-09-25T10:00:00' }),
                makeBetLeg({ match_name: 'Live B', status: 'Live', datetime: '2026-09-25T12:00:00' }),
                makeBetLeg({ match_name: 'Live C', status: 'Live', datetime: '2026-09-25T13:00:00' }),
            ],
        });
        render(<SlipCard slip={slip} onCardClick={() => {}} />);
        expect(screen.getByText('Live B')).toBeInTheDocument();
        expect(screen.getByText('Live C')).toBeInTheDocument();
        expect(screen.queryByText('Done A')).not.toBeInTheDocument();
    });

    it('won slip footer shows net profit', () => {
        render(<SlipCard slip={makeSlip({ slip_status: 'Won', total_odds: 2.5, units: 1 })} />);
        // netProfit = (2.5-1)*1 = +1.50
        expect(screen.getByText('+1.50')).toBeInTheDocument();
    });

    it('shows cash-out P&L while retaining the live outcome status', () => {
        const onCashout = vi.fn();
        render(
            <SlipCard
                slip={makeSlip({ slip_status: 'Live', units: 1, cashout_return: 2.5, cashout_value: 3 })}
                onCashout={onCashout}
            />,
        );

        expect(screen.getByText('Live')).toBeInTheDocument();
        expect(screen.getByText('Cashed out · 2.50u')).toBeInTheDocument();
        expect(screen.getByText('+1.50')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: /Cash out/ })).not.toBeInTheDocument();
    });

    it('shows the final outcome and cashed-out label after a match settles', () => {
        render(
            <SlipCard
                slip={makeSlip({
                    slip_status: 'Won',
                    cashout_return: 1.07,
                    legs: [makeBetLeg({ status: 'Won', final_score: '0:6' })],
                })}
            />,
        );

        expect(screen.getByText('Won')).toBeInTheDocument();
        expect(screen.getByText('Cashed out · 1.07u')).toBeInTheDocument();
    });

    it('keeps cash-out visible but disabled while a fresh live quote is unavailable', () => {
        render(
            <SlipCard
                slip={makeSlip({
                    slip_status: 'Live',
                    cashout_value: null,
                    legs: [makeBetLeg({ status: 'Live', final_score: '2:0' })],
                })}
                onCashout={vi.fn()}
            />,
        );

        const button = screen.getByRole('button', { name: 'Cash out slip 1 temporarily unavailable' });
        expect(button).toBeDisabled();
        expect(button).toHaveTextContent('CO unavailable');
    });

    it('card click fires onCardClick', async () => {
        const user = userEvent.setup();
        const onCardClick = vi.fn();
        render(<SlipCard slip={makeSlip()} onCardClick={onCardClick} />);
        // match-name anchor has stopPropagation — click a neutral area (footer)
        await user.click(screen.getByText('1u'));
        expect(onCardClick).toHaveBeenCalledTimes(1);
    });
});


describe('SlipDetailModal', () => {
    it('renders nothing when slip is null', () => {
        const { container } = render(<SlipDetailModal slip={null} onClose={() => {}} />);
        expect(container).toBeEmptyDOMElement();
    });

    it('backdrop click fires onClose', async () => {
        const user = userEvent.setup();
        const onClose = vi.fn();
        const { container } = render(<SlipDetailModal slip={makeSlip()} onClose={onClose} />);
        const backdrop = container.querySelector('[class*="backdrop-blur-sm"]');
        expect(backdrop).not.toBeNull();
        await user.click(backdrop as HTMLElement);
        expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('Escape key fires onClose', () => {
        const onClose = vi.fn();
        render(<SlipDetailModal slip={makeSlip()} onClose={onClose} />);
        fireEvent.keyDown(window, { key: 'Escape' });
        expect(onClose).toHaveBeenCalledTimes(1);
    });
});

// ── Gap-closing: SlipDetailModal content ──

describe('SlipDetailModal — content', () => {
    it('uses the date and profile as the title and shows slip summary details', () => {
        render(<SlipDetailModal slip={makeSlip({
            legs: [
                makeBetLeg({ status: 'Won' }),
                makeBetLeg({ status: 'Lost', match_name: 'Match B' }),
                makeBetLeg({ status: 'Live', match_name: 'Match C' }),
                makeBetLeg({ status: 'Pending', match_name: 'Match D' }),
            ],
        })} onClose={() => {}} />);
        expect(screen.getByRole('heading', { name: '2026-09-24' })).toBeInTheDocument();
        expect(screen.getByText('LOW')).toBeInTheDocument();
        expect(screen.queryByRole('heading', { name: 'Betting Slip' })).not.toBeInTheDocument();
        expect(screen.getByText('Status')).toBeInTheDocument();
        expect(screen.getByText('Stake')).toBeInTheDocument();
        expect(screen.getByText('Legs')).toBeInTheDocument();
        expect(screen.getByText('4')).toBeInTheDocument();
        expect(screen.getByText('Odds')).toBeInTheDocument();
        expect(screen.getByText('1.90')).toBeInTheDocument();
        expect(screen.getByText('Potential Win')).toBeInTheDocument();
        expect(screen.queryByText('Total Odds')).not.toBeInTheDocument();
        const statusSummary = screen.getAllByRole('group', { name: 'Leg status summary' }).at(-1);
        expect(statusSummary).toHaveTextContent('1Won');
        expect(statusSummary).toHaveTextContent('1Lost');
        expect(statusSummary).toHaveTextContent('1Live');
        expect(statusSummary).toHaveTextContent('1Pending');
    });

    it('hides zero live and pending counts and expands remaining summary tiles', () => {
        render(<SlipDetailModal slip={makeSlip({
            legs: [
                makeBetLeg({ status: 'Won' }),
                makeBetLeg({ status: 'Lost', match_name: 'Match B' }),
            ],
        })} onClose={() => {}} />);

        const summary = screen.getAllByRole('group', { name: 'Leg status summary' }).at(-1);
        expect(summary).toHaveTextContent('Won');
        expect(summary).toHaveTextContent('Lost');
        expect(summary).not.toHaveTextContent('Live');
        expect(summary).not.toHaveTextContent('Pending');
        expect(summary).toHaveStyle({ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' });
        expect(summary?.children).toHaveLength(2);
    });

    it('renders all legs (no truncation in modal)', () => {
        const slip = makeSlip({
            legs: [
                makeBetLeg({ match_name: 'Match A' }),
                makeBetLeg({ match_name: 'Match B' }),
                makeBetLeg({ match_name: 'Match C' }),
                makeBetLeg({ match_name: 'Match D' }),
            ],
        });
        render(<SlipDetailModal slip={slip} onClose={() => {}} />);
        expect(screen.getByText('Match A')).toBeInTheDocument();
        expect(screen.getByText('Match B')).toBeInTheDocument();
        expect(screen.getByText('Match C')).toBeInTheDocument();
        expect(screen.getByText('Match D')).toBeInTheDocument();
    });

    it('sorts all legs by date ascending while keeping live legs visible first', () => {
        const slip = makeSlip({
            slip_status: 'Live',
            legs: [
                makeBetLeg({ match_name: 'Later', datetime: '2026-09-25T14:00:00' }),
                makeBetLeg({ match_name: 'Live match', status: 'Live', datetime: '2026-09-25T15:00:00' }),
                makeBetLeg({ match_name: 'Earlier', datetime: '2026-09-25T10:00:00' }),
            ],
        });
        const { container } = render(<SlipDetailModal slip={slip} onClose={() => {}} />);
        const text = container.textContent!;
        expect(text.indexOf('Live match')).toBeLessThan(text.indexOf('Earlier'));
        expect(text.indexOf('Earlier')).toBeLessThan(text.indexOf('Later'));
    });

    it('renders slip profile + status badges in modal header', () => {
        render(<SlipDetailModal slip={makeSlip()} onClose={() => {}} />);
        expect(screen.getByRole('heading', { name: '2026-09-24' })).toBeInTheDocument();
        expect(screen.getByText('LOW')).toBeInTheDocument();
        expect(screen.getAllByText('Pending')).not.toHaveLength(0);
        expect(screen.getByText('Status')).toBeInTheDocument();
        expect(screen.getByText('Stake')).toBeInTheDocument();
    });
});

describe('SlipDetailModal — settled footer', () => {
    it('Won slip shows net profit in header (calculateNetProfit branch)', () => {
        render(<SlipDetailModal slip={makeSlip({ slip_status: 'Won', total_odds: 2.5, units: 1 })} onClose={() => {}} />);
        expect(screen.getByText(/\+1\.50/)).toBeInTheDocument();
    });

    it('shows a lost outcome separately from a profitable cash-out return', () => {
        render(
            <SlipDetailModal
                slip={makeSlip({ slip_status: 'Lost', units: 1, total_odds: 4, cashout_return: 2.5 })}
                onClose={() => {}}
            />,
        );

        expect(screen.getAllByText('Lost')).toHaveLength(2);
        expect(screen.getByText('Cash-out P&L')).toBeInTheDocument();
        expect(screen.getByText('+1.50u')).toBeInTheDocument();
    });
});
