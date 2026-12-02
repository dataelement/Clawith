import { useEffect, useState } from 'react';
import {
    IconCheck,
    IconChevronDown,
    IconChevronUp,
    IconCopy,
    IconCpu,
    IconSparkles,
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
                padding: '6px 12px',
                borderRadius: '10px',
                background: 'rgba(99, 102, 241, 0.06)',
                border: '1px solid rgba(99, 102, 241, 0.16)',
                color: '#4f46e5',
                fontSize: '13px',
                fontWeight: 500,
                letterSpacing: '-0.01em',
            }}
        >
            <IconSparkles
                size={15}
                stroke={1.9}
                style={{
                    color: '#6366f1',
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
                    fontSize: '12px',
                    fontWeight: 450,
                    lineHeight: 1.4,
                    transition: 'color 0.15s ease',
                }}
                title="点击查看 DeepSeek Harness (dsh) 本轮执行轨迹"
            >
                <span>已完成，用时 {durationLabel}</span>
                {expanded ? (
                    <IconChevronUp size={13} stroke={1.8} />
                ) : (
                    <IconChevronDown size={13} stroke={1.8} />
                )}
            </button>

            {expanded && (
                <div
                    style={{
                        marginTop: '6px',
                        padding: '8px 10px',
                        borderRadius: '8px',
                        background: 'var(--bg-secondary)',
                        border: '1px solid var(--border-subtle)',
                        fontSize: '12px',
                        color: 'var(--text-secondary)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '6px',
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
                                background: 'rgba(99, 102, 241, 0.1)',
                                color: '#4f46e5',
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

    const cacheHitPct =
        meta.cache_read_tokens > 0 && meta.input_tokens + meta.cache_read_tokens > 0
            ? Math.round(
                  (meta.cache_read_tokens /
                      (meta.input_tokens + meta.cache_read_tokens)) *
                      100,
              )
            : null;

    return (
        <div
            style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '10px',
                marginTop: '4px',
                fontSize: '12px',
                color: 'var(--text-tertiary)',
                userSelect: 'none',
            }}
        >
            <button
                type="button"
                onClick={handleCopy}
                title={copied ? '已复制' : '复制回复'}
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    padding: '2px',
                    background: 'transparent',
                    border: 'none',
                    cursor: 'pointer',
                    color: copied ? '#16a34a' : 'var(--text-tertiary)',
                }}
            >
                {copied ? <IconCheck size={14} stroke={1.9} /> : <IconCopy size={14} stroke={1.7} />}
            </button>

            <span
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '4px',
                    color: 'var(--text-tertiary)',
                    fontVariantNumeric: 'tabular-nums',
                }}
            >
                <IconCpu size={13} stroke={1.6} />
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
                <span style={{ fontVariantNumeric: 'tabular-nums', opacity: 0.85 }}>
                    {timeLabel}
                </span>
            )}
        </div>
    );
}
