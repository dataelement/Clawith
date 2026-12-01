import { useState } from 'react';
import { IconArrowRight, IconCheck, IconFileDescription, IconPencil, IconPlus } from '@tabler/icons-react';
import type { BusinessSop, SopRecord } from './types';

interface Props {
    record: SopRecord;
    hasResume: boolean;
    hired: boolean;
    busy: boolean;
    canGenerate: boolean;
    onSave: (draft: BusinessSop) => void;
    onConfirm: (draft: BusinessSop) => void;
    onReopen: () => void;
    onGenerate: () => void;
    onAnswer: (question: string) => void;
}

export function BusinessSopPanel({ record, hasResume, hired, busy, canGenerate, onSave, onConfirm, onReopen, onGenerate, onAnswer }: Props) {
    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState(record.draft);
    const [inputText, setInputText] = useState('');
    const [boundaryText, setBoundaryText] = useState('');
    const confirmed = Boolean(record.confirmed_at);
    const lines = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean);
    const preview = editing ? { ...draft, inputs: lines(inputText), boundaries: lines(boundaryText) } : record.draft;
    const complete = [preview.goal, preview.trigger, preview.output].every(value => value.trim())
        && preview.inputs.length > 0 && preview.boundaries.length > 0 && preview.rules.length > 0
        && preview.rules.every(rule => rule.condition.trim() && rule.action.trim());
    const canConfirm = complete && !preview.open_questions.length && !busy && canGenerate;
    const populated = Boolean(preview.goal || preview.trigger || preview.rules.length || preview.open_questions.length);

    function edit() {
        setInputText(record.draft.inputs.join('\n'));
        setBoundaryText(record.draft.boundaries.join('\n'));
        setDraft(record.draft);
        setEditing(true);
    }

    function changeRule(index: number, field: 'condition' | 'action', value: string) {
        setDraft(current => ({ ...current, rules: current.rules.map((rule, i) => i === index ? { ...rule, [field]: value } : rule) }));
    }

    return <section className="recruit-sop" aria-label="业务 SOP">
        <div className="recruit-sop-heading">
            <div className="recruit-avatar"><IconFileDescription size={18} /></div>
            <div><h2>业务 SOP</h2><p>确认工作的做法，再生成员工简历和试做题。</p></div>
            <span className={`recruit-badge${confirmed ? ' is-success' : ''}`}>{confirmed ? '已确认' : '待确认'}</span>
        </div>
        {preview.open_questions.length > 0 && <div className="recruit-sop-questions">
            <h3>需要你确认</h3>
            <ul>{preview.open_questions.map((question, index) => <li key={index}>
                <span>{question}</span>
                <button type="button" className="btn btn-ghost" disabled={busy || editing} onClick={() => onAnswer(question)}>补充说明</button>
            </li>)}</ul>
        </div>}
        {editing ? <div className="recruit-sop-form">
            <label>工作目标<input className="form-input" value={draft.goal} maxLength={900} onChange={event => setDraft(current => ({ ...current, goal: event.target.value }))} /></label>
            <label>什么时候开始<input className="form-input" value={draft.trigger} maxLength={900} onChange={event => setDraft(current => ({ ...current, trigger: event.target.value }))} /></label>
            <label>输入与来源<textarea className="form-input" value={inputText} rows={3} onChange={event => setInputText(event.target.value)} /></label>
            <div><h3>判断规则</h3>
                {draft.rules.map((rule, index) => <div className="recruit-sop-rule-editor" key={index}>
                    <label>如果<textarea className="form-input" value={rule.condition} rows={2} maxLength={500} onChange={event => changeRule(index, 'condition', event.target.value)} /></label>
                    <label>就这样做<textarea className="form-input" value={rule.action} rows={2} maxLength={500} onChange={event => changeRule(index, 'action', event.target.value)} /></label>
                    <button type="button" className="btn btn-ghost" aria-label={`删除规则 ${index + 1}`}
                        onClick={() => setDraft(current => ({ ...current, rules: current.rules.filter((_, i) => i !== index) }))}>删除</button>
                </div>)}
                <button type="button" className="btn btn-ghost" disabled={draft.rules.length >= 10}
                    onClick={() => setDraft(current => ({ ...current, rules: [...current.rules, { condition: '', action: '' }] }))}><IconPlus size={14} />添加规则</button>
            </div>
            <label>交付内容<textarea className="form-input" value={draft.output} rows={2} maxLength={900}
                onChange={event => setDraft(current => ({ ...current, output: event.target.value }))} /></label>
            <label>操作边界<textarea className="form-input" value={boundaryText} rows={3} onChange={event => setBoundaryText(event.target.value)} /></label>
        </div> : populated ? <div className="recruit-sop-summary">
            <dl>
                <dt>工作目标</dt><dd>{preview.goal || '待补充'}</dd>
                <dt>什么时候开始</dt><dd>{preview.trigger || '待补充'}</dd>
                <dt>输入与来源</dt><dd>{preview.inputs.join('、') || '待补充'}</dd>
                <dt>交付内容</dt><dd>{preview.output || '待补充'}</dd>
            </dl>
            <h3>判断规则</h3>
            {preview.rules.length ? <ol className="recruit-sop-rules">{preview.rules.map((rule, index) =>
                <li key={index}><strong>{rule.condition}</strong><p>{rule.action}</p></li>)}</ol> : <p>待补充</p>}
            <h3>操作边界</h3>
            {preview.boundaries.length ? <ul className="recruit-sop-boundaries">{preview.boundaries.map((boundary, index) =>
                <li key={index}>{boundary}</li>)}</ul> : <p>待补充</p>}
        </div> : <div className="recruit-sop-start">
            <h3>从一件典型工作开始</h3>
            <p>告诉 HR 收到什么、怎么判断和最后交付什么。重点说说遇到例外时怎么办。</p>
        </div>}
        {!hired && confirmed && hasResume && <p>修订后需要重新确认 SOP、生成简历和试做。历史试做可继续查看。</p>}
        {!hired && <div className="recruit-sop-actions">
            {confirmed ? <>
                <button type="button" className="btn btn-secondary" disabled={busy} onClick={onReopen}><IconPencil size={14} />修订 SOP</button>
                {!hasResume && <button type="button" className="btn btn-primary" disabled={busy || !canGenerate} onClick={onGenerate}>生成员工简历<IconArrowRight size={14} /></button>}
            </> : <>
                {editing ? <>
                    <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => setEditing(false)}>取消</button>
                    <button type="button" className="btn btn-secondary" disabled={busy || draft.rules.some(rule => !rule.condition.trim() || !rule.action.trim())}
                        onClick={() => onSave(preview)}>保存修改</button>
                </> : <button type="button" className="btn btn-secondary" disabled={busy} onClick={edit}><IconPencil size={14} />编辑 SOP</button>}
                <button type="button" className="btn btn-primary" disabled={!canConfirm} onClick={() => onConfirm(preview)}>
                    <IconCheck size={15} />确认 SOP，生成简历
                </button>
            </>}
        </div>}
    </section>;
}
