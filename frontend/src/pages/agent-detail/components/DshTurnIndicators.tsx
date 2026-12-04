import { useEffect, useState } from 'react';
import {
    IconCheck,
    IconChevronDown,
    IconChevronUp,
    IconCopy,
    IconCpu,
    IconDatabase,
    IconRefresh,
    IconShare3,
    IconSparkles,
    IconThumbDown,
    IconThumbUp,
    IconTool,
} from '@tabler/icons-react';

export interface DshTraceItem {
    type: string;
    name?: string;
    summary?: string;
}

export interface DshTurnMeta {
    runtime_engine: string;
    duration_ms: number;
    input_tokens: number;
    output_tokens: number;
    cache_read_tokens: number;
    total_tokens: number;
    tool_calls: number;
    steps: number;
    dsh_session_id?: string;
    trace?: DshTraceItem[];
}

export function formatTokenCount(tokens: number): string {
    if (tokens >= 1_000_000) {
        return `${(tokens / 1_000_000).toFixed(1)}M tok`;
    }
    if (tokens >= 1_000) {
        return `${(tokens / 1_000).toFixed(tokens >= 10_000 ? 0 : 1)}K tok`;
    }
    return `${tokens} tok`;
}

export function formatDurationSeconds(durationMs: number): string {
    const seconds = Math.max(1, Math.round(durationMs / 1000));
    if (seconds < 60) {
        return `${seconds} 秒`;
    }
    const mins = Math.floor(seconds / 60);
    const rem = seconds % 60;
    return rem > 0 ? `${mins} 分 ${rem} 秒` : `${mins} 分`;
}

interface DshThinkingIndicatorProps {
    startedAtMs?: number;
    label?: string;
}

export function DshThinkingIndicator({
    startedAtMs,
    label = '深度求索中',
}: DshThinkingIndicatorProps) {
    const [elapsedSec, setElapsedSec] = useState<number>(() =>
        startedAtMs ? Math.max(1, Math.floor((Date.now() - startedAtMs) / 1000)) : 1,
    );

    useEffect(() => {
        const origin = startedAtMs ?? Date.now();
        const timer = window.setInterval(() => {
            setElapsedSec(Math.max(1, Math.floor((Date.now() - origin) / 1000)));
        }, 1000);
        return () => window.clearInterval(timer);
    }, [startedAtMs]);

    return (
        <div
            style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '7px',
                padding: '4px 2px',
                color: '#4f6ef7',
                fontSize: '13.5px',
                fontWeight: 500,
                letterSpacing: '-0.01em',
                fontVariantNumeric: 'tabular-nums',
            }}
        >
            <IconSparkles
                size={15}
                stroke={2}
                style={{
                    color: '#4f6ef7',
                    animation: 'pulse 1.5s ease-in-out infinite',
                    flexShrink: 0,
                }}
            />
            <span>
                {label}，用时 {elapsedSec} 秒…
            </span>
        </div>
    );
}

interface DshCompletedHeaderProps {
    meta: DshTurnMeta;
}

export function DshCompletedHeader({ meta }: DshCompletedHeaderProps) {
    const [expanded, setExpanded] = useState(false);

    const handleToggle = () => {
        setExpanded((prev) => !prev);
    };

    const traceItems = meta.trace ?? [];
    const durationLabel = formatDurationSeconds(meta.duration_ms);

    return (
        <div style={{ marginBottom: '6px' }}>
            <button
                type="button"
                onClick={handleToggle}
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '4px',
                    padding: '2px 0',
                    background: 'transparent',
                    border: 'none',
                    cursor: 'pointer',
                    color: 'var(--text-tertiary)',
                    fontSize: '12.5px',
                    fontWeight: 450,
                    lineHeight: 1.4,
                    fontVariantNumeric: 'tabular-nums',
                    transition: 'color 0.15s ease',
                }}
                title="点击展开 DeepSeek Harness (dsh) 本轮执行轨迹"
            >
                <span>已完成，用时 {durationLabel}</span>
                {expanded ? (
                    <IconChevronUp size={13} stroke={1.7} />
                ) : (
                    <IconChevronDown size={13} stroke={1.7} />
                )}
            </button>

            {expanded && (
                <div
                    style={{
                        marginTop: '6px',
                        padding: '8px 11px',
                        borderRadius: '8px',
                        background: 'var(--bg-secondary)',
                        border: '1px solid var(--border-subtle)',
                        fontSize: '12px',
                        color: 'var(--text-secondary)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '6px',
                        maxWidth: '520px',
                    }}
                >
                    <div
                        style={{
                            display: 'flex',
                            alignItems: 'center',
                            flexWrap: 'wrap',
                            gap: '8px',
                        }}
                    >
                        <span
                            style={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: '4px',
                                padding: '1px 6px',
                                borderRadius: '5px',
                                background: 'rgba(79, 110, 247, 0.1)',
                                color: '#4f6ef7',
                                fontWeight: 600,
                                fontSize: '11px',
                            }}
                        >
                            <IconCpu size={12} stroke={1.8} />
                            DSH Runtime
                        </span>
                        <span>{meta.steps} 步</span>
                        {meta.tool_calls > 0 && <span>· {meta.tool_calls} 次工具调用</span>}
                        {meta.total_tokens > 0 && (
                            <span>· {formatTokenCount(meta.total_tokens)}</span>
                        )}
                        {meta.dsh_session_id && (
                            <span
                                style={{
                                    color: 'var(--text-tertiary)',
                                    fontFamily: 'monospace',
                                    fontSize: '11px',
                                }}
                            >
                                {meta.dsh_session_id}
                            </span>
                        )}
                    </div>

                    {traceItems.length > 0 && (
                        <div
                            style={{
                                display: 'flex',
                                flexWrap: 'wrap',
                                gap: '4px',
                                paddingTop: '2px',
                            }}
                        >
                            {traceItems.map((item, idx) => (
                                <span
                                    key={`${item.type}-${item.name ?? idx}-${idx}`}
                                    style={{
                                        display: 'inline-flex',
                                        alignItems: 'center',
                                        gap: '3px',
                                        padding: '2px 6px',
                                        borderRadius: '4px',
                                        background: 'var(--bg-primary)',
                                        border: '1px solid var(--border-subtle)',
                                        fontSize: '11px',
                                        color: 'var(--text-secondary)',
                                    }}
                                >
                                    <IconTool size={11} stroke={1.8} />
                                    {item.name || item.summary || item.type}
                                </span>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

interface DshMessageFooterProps {
    meta: DshTurnMeta;
    content: string;
    timeLabel?: string;
}

export function DshMessageFooter({
    meta,
    content,
    timeLabel,
}: DshMessageFooterProps) {
    const [copied, setCopied] = useState(false);
    const [shared, setShared] = useState(false);
    const [feedback, setFeedback] = useState<'up' | 'down' | null>(null);

    const handleCopy = () => {
        if (!content) return;
        navigator.clipboard.writeText(content).then(
            () => {
                setCopied(true);
                window.setTimeout(() => setCopied(false), 1600);
            },
            () => {
                // Ignore clipboard permission errors in non-secure contexts.
            },
        );
    };

    const handleShare = () => {
        if (!content) return;
        navigator.clipboard.writeText(content).then(
            () => {
                setShared(true);
                window.setTimeout(() => setShared(false), 1600);
            },
            () => {
                // Ignore clipboard permission errors in non-secure contexts.
            },
        );
    };

    const cacheHitPct =
        meta.cache_read_tokens > 0 && meta.input_tokens + meta.cache_read_tokens > 0
            ? Math.round(
                  (meta.cache_read_tokens /
                      (meta.input_tokens + meta.cache_read_tokens)) *
                      100,
              )
            : null;

    const iconBtnStyle = (active: boolean, activeColor = '#4f6ef7') => ({
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '3px',
        borderRadius: '5px',
        background: 'transparent',
        border: 'none',
        cursor: 'pointer',
        color: active ? activeColor : 'var(--text-tertiary)',
        transition: 'color 0.15s ease',
    });

    return (
        <div
            style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                marginTop: '6px',
                fontSize: '12px',
                color: 'var(--text-tertiary)',
                userSelect: 'none',
            }}
        >
            <button
                type="button"
                onClick={handleCopy}
                title={copied ? '已复制' : '复制回复'}
                style={iconBtnStyle(copied, '#16a34a')}
            >
                {copied ? <IconCheck size={14} stroke={1.9} /> : <IconCopy size={14} stroke={1.6} />}
            </button>
            <button
                type="button"
                onClick={() => setFeedback((prev) => (prev === 'up' ? null : 'up'))}
                title="有帮助"
                style={iconBtnStyle(feedback === 'up')}
            >
                <IconThumbUp size={14} stroke={1.6} />
            </button>
            <button
                type="button"
                onClick={() => setFeedback((prev) => (prev === 'down' ? null : 'down'))}
                title="需改进"
                style={iconBtnStyle(feedback === 'down', '#ef4444')}
            >
                <IconThumbDown size={14} stroke={1.6} />
            </button>
            <button
                type="button"
                onClick={handleShare}
                title={shared ? '已复制分享内容' : '分享'}
                style={iconBtnStyle(shared, '#16a34a')}
            >
                {shared ? <IconCheck size={14} stroke={1.9} /> : <IconShare3 size={14} stroke={1.6} />}
            </button>

            <span
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '4px',
                    marginLeft: '6px',
                    color: 'var(--text-tertiary)',
                    fontVariantNumeric: 'tabular-nums',
                }}
            >
                <IconDatabase size={13} stroke={1.6} />
                {meta.total_tokens > 0 ? (
                    <span>用量 {formatTokenCount(meta.total_tokens)}</span>
                ) : (
                    <span>DSH · {meta.steps} 步</span>
                )}
                {cacheHitPct !== null && (
                    <span style={{ opacity: 0.85 }}>· 缓存命中 {cacheHitPct}%</span>
                )}
            </span>

            {timeLabel && (
                <span
                    style={{
                        marginLeft: '6px',
                        fontVariantNumeric: 'tabular-nums',
                        opacity: 0.85,
                    }}
                >
                    {timeLabel}
                </span>
            )}
        </div>
    );
}

interface DshSessionStatusBarProps {
    metas: DshTurnMeta[];
}

export function DshSessionStatusBar({ metas }: DshSessionStatusBarProps) {
    if (metas.length === 0) {
        return null;
    }

    const totalTurns = metas.length;
    const totalSteps = metas.reduce((acc, m) => acc + (m.steps || 1), 0);
    const totalTokens = metas.reduce((acc, m) => acc + (m.total_tokens || 0), 0);
    const totalInput = metas.reduce((acc, m) => acc + (m.input_tokens || 0), 0);
    const totalCache = metas.reduce((acc, m) => acc + (m.cache_read_tokens || 0), 0);
    const cacheHitPct =
        totalCache > 0 && totalInput + totalCache > 0
            ? Math.round((totalCache / (totalInput + totalCache)) * 100)
            : null;

    return (
        <div
            style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                gap: '14px',
                padding: '4px 12px 6px',
                fontSize: '11.5px',
                color: 'var(--text-tertiary)',
                fontVariantNumeric: 'tabular-nums',
                userSelect: 'none',
            }}
        >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                <IconRefresh size={12} stroke={1.6} />
                <span>
                    {totalTurns} 轮 {totalSteps} 步
                </span>
            </span>

            {totalTokens > 0 && (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                    <IconDatabase size={12} stroke={1.6} />
                    <span>{formatTokenCount(totalTokens)}</span>
                </span>
            )}

            {cacheHitPct !== null && <span>缓存命中 {cacheHitPct}%</span>}

            <span
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '3px',
                    color: '#4f6ef7',
                    fontWeight: 500,
                }}
            >
                <IconCpu size={12} stroke={1.7} />
                <span>DSH</span>
            </span>
        </div>
    );
}
