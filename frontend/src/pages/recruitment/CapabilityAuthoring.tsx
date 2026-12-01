import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import MarkdownRenderer from '../../components/MarkdownRenderer';
import { recruitmentApi } from '../../services/recruitmentApi';
import type { AuthoredToolInput, Capability, CapabilityDraft, Dossier, Resource } from './types';

interface Props {
    row: Dossier;
    capability: Capability;
    tools: Resource[];
    modelId: string;
    busy: boolean;
    onClose: () => void;
    onBound: (row: Dossier) => void;
}

export function CapabilityAuthoring({ row, capability, tools, modelId, busy, onClose, onBound }: Props) {
    const canAuthor = Boolean(row.sop?.confirmed_at);
    const [resource, setResource] = useState(() => canAuthor && capability.needs_setup.length
        ? 'author' : capability.tool_ids[0] ? `tool:${capability.tool_ids[0]}` : '');
    const [inputKey, setInputKey] = useState('record_id');
    const [dataContract, setDataContract] = useState('');
    const [dataset, setDataset] = useState('');
    const [samples, setSamples] = useState('');
    const [requirement, setRequirement] = useState(capability.needs_setup.length === 1 ? capability.needs_setup[0] : '');
    const [draft, setDraft] = useState<CapabilityDraft | null>(null);
    const [pending, setPending] = useState(false);
    const [error, setError] = useState('');
    const sources = useQuery({ queryKey: ['recruitment-authoring-sources'], queryFn: recruitmentApi.authoringSources });
    const disabled = busy || pending;
    const sourceId = resource.startsWith('source:') ? resource.slice(7) : undefined;
    const toolId = resource.startsWith('tool:') ? resource.slice(5) : undefined;
    const authored = resource === 'author';
    const toolChecks = draft?.tool_checks || [];
    const canBind = !toolChecks.some(check => !check.passed);

    async function generate() {
        setPending(true);
        setError('');
        try {
            let authoredTool: AuthoredToolInput | undefined;
            if (authored) {
                let parsedData: unknown;
                let parsedSamples: unknown;
                try {
                    parsedData = JSON.parse(dataset);
                    parsedSamples = JSON.parse(samples);
                } catch {
                    throw new Error('请检查只读数据和试跑样例的 JSON 格式');
                }
                if (!parsedData || typeof parsedData !== 'object' || Array.isArray(parsedData) || !Array.isArray(parsedSamples)) {
                    throw new Error('只读数据需要是 JSON 对象，试跑样例需要是 JSON 数组');
                }
                authoredTool = {
                    input_key: inputKey.trim(), data_contract: dataContract.trim(),
                    dataset: parsedData as AuthoredToolInput['dataset'], samples: parsedSamples,
                };
            }
            setDraft(await recruitmentApi.draftCapability(row, {
                capability_key: capability.key, model_id: modelId,
                tool_id: toolId, source_id: sourceId, requirement: requirement || undefined, authored_tool: authoredTool,
            }));
        } catch (err) {
            setError(err instanceof Error ? err.message : '能力草稿生成失败，请重试');
        } finally {
            setPending(false);
        }
    }

    async function apply() {
        if (!draft || !canBind) return;
        setPending(true);
        setError('');
        try {
            onBound(await recruitmentApi.applyCapability(row, draft.id));
        } catch (err) {
            setError(err instanceof Error ? err.message : '能力绑定失败，请重试');
        } finally {
            setPending(false);
        }
    }

    return <section className="recruit-authoring" aria-label="HR 制作能力">
        <div className="recruit-section-title">
            <h3>制作能力 · {capability.name}</h3>
            <button type="button" className="btn btn-ghost" disabled={disabled} onClick={onClose}>关闭</button>
        </div>
        {!draft ? <>
            <label>工具来源
                <select className="form-input" value={resource} disabled={disabled} onChange={event => setResource(event.target.value)}>
                    <option value="">仅编写 Skill</option>
                    {canAuthor && <option value="author">让 HR 新写只读 Tool</option>}
                    <optgroup label="现有工具">{tools.map(tool => <option key={tool.id} value={`tool:${tool.id}`}>{tool.name}</option>)}</optgroup>
                    {!!sources.data?.length && <optgroup label="已授权的新工具来源">
                        {sources.data.map(source => <option key={source.id} value={`source:${source.id}`}>{source.label}</option>)}
                    </optgroup>}
                </select>
            </label>
            {sources.isError && <p role="status">新工具来源暂时无法加载，可继续使用现有工具。</p>}
            {authored && <fieldset className="recruit-tool-material">
                <legend>工具数据</legend>
                <label>单号参数名
                    <input className="form-input" value={inputKey} disabled={disabled} placeholder="work_order"
                        maxLength={48} onChange={event => setInputKey(event.target.value)} />
                </label>
                <label>数据字段说明
                    <textarea className="form-input" value={dataContract} disabled={disabled} maxLength={4000}
                        placeholder="说明有哪些数据、各字段的含义，以及希望工具返回什么" rows={3}
                        onChange={event => setDataContract(event.target.value)} />
                </label>
                <label>只读数据（JSON 对象）
                    <textarea className="form-input" value={dataset} disabled={disabled} rows={3}
                        placeholder={'{"orders":{"DEMO-100":{"quantity":4}}}'}
                        onChange={event => setDataset(event.target.value)} />
                </label>
                <label>试跑样例（JSON 数组）
                    <textarea className="form-input" value={samples} disabled={disabled} rows={4}
                        placeholder={'[{"label":"有记录","arguments":{"record_id":"DEMO-100"},"expected":{"quantity":4}}, {"label":"查无单号","arguments":{"record_id":"DEMO-000"},"expected":{"status":"NOT_FOUND"}}]'}
                        onChange={event => setSamples(event.target.value)} />
                </label>
                <p className="recruit-muted">提供 2–5 个不同单号的样例和预期结果。HR 用字段说明编写规则，系统再用你提供的数据试跑。</p>
            </fieldset>}
            {!!capability.needs_setup.length && <label>要解决的待准备项
                <select className="form-input" value={requirement} disabled={disabled} onChange={event => setRequirement(event.target.value)}>
                    <option value="">保留全部待准备项</option>
                    {capability.needs_setup.map(item => <option key={item}>{item}</option>)}
                </select>
            </label>}
            <button type="button" className="btn btn-secondary" disabled={disabled || (!!requirement && !resource) || (authored && ![inputKey, dataContract, dataset, samples].every(value => value.trim()))}
                onClick={() => void generate()}>{pending ? 'HR 正在制作…' : authored ? '编写 Skill 和 Tool' : '生成 Skill 草稿'}</button>
        </> : <>
            {draft.tool_name && <p>关联工具 · {draft.tool_name}</p>}
            {draft.authored_plan && <>
                <p>{draft.authored_plan.description}</p>
                <details>
                    <summary>查看 Tool 规则</summary>
                    <pre className="recruit-authoring-preview">{JSON.stringify(draft.authored_plan, null, 2)}</pre>
                </details>
                <div className="recruit-tool-checks">
                    <strong>样例试跑 {toolChecks.filter(check => check.passed).length}/{toolChecks.length} 通过</strong>
                    {toolChecks.map(check => <details key={check.label}>
                        <summary>{check.label} · {check.passed ? '通过' : '未通过'}</summary>
                        <pre className="recruit-authoring-preview">{JSON.stringify({ 预期: check.expected, 实际: check.actual }, null, 2)}</pre>
                    </details>)}
                    {!canBind && <p role="alert">样例全部通过后才能绑定。请返回修改说明或样例，再让 HR 编写。</p>}
                </div>
            </>}
            {!!draft.sample_labels.length && <p>将试跑 {draft.sample_labels.join('、')}</p>}
            <details open><summary>预览 Skill</summary>
                <div className="recruit-authoring-preview"><MarkdownRenderer content={draft.markdown.replace(/^---[\s\S]*?---\s*/, '')} /></div>
            </details>
            <div className="recruit-authoring-actions">
                <button type="button" className="btn btn-secondary" disabled={disabled} onClick={() => { setDraft(null); setError(''); }}>返回修改</button>
                <button type="button" className="btn btn-primary" disabled={disabled || !canBind} onClick={() => void apply()}>
                    {pending ? '正在准备并绑定…' : draft.authored_plan ? '绑定 Skill 和 Tool' : draft.sample_labels.length ? '试跑并绑定' : '绑定到简历'}
                </button>
            </div>
        </>}
        {error && <p className="recruit-pending" role="alert">{error}</p>}
    </section>;
}
