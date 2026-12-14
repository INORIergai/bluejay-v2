import { useState } from 'react';
import { EMPLOYEE_AVATAR_PRESETS, employeeAvatarImage } from '../employee';

export default function PortraitPicker({ value, onChange, includeLegacy = false }: {
  value: string;
  onChange: (key: string) => void;
  includeLegacy?: boolean;
}) {
  const [query, setQuery] = useState('');
  const [department, setDepartment] = useState('');
  const options = EMPLOYEE_AVATAR_PRESETS.filter(item => includeLegacy || item.department);
  const groups = Array.from(new Set(options.map(item => item.department || '经典头像')));
  const filtered = options.filter(item =>
    (!department || (item.department || '经典头像') === department) &&
    (item.label + item.key + item.department).toLowerCase().includes(query.trim().toLowerCase()));
  const selected = options.find(item => item.key === value);
  return <section className="my-3 space-y-2 text-sm">
    <div className="flex items-center justify-between gap-2">
      <strong>员工形象 · {selected?.label || '沿用默认形象'}</strong>
      {value && !includeLegacy && <button type="button" onClick={() => onChange('')}>恢复默认</button>}
    </div>
    <div className="flex gap-2">
      <input className="min-w-0 flex-1 rounded-lg border px-3 py-2" aria-label="搜索形象" placeholder="搜索岗位或部门"
        value={query} onChange={e => setQuery(e.target.value)} />
      <select aria-label="形象分类" className="rounded-lg border px-2" value={department} onChange={e => setDepartment(e.target.value)}>
        <option value="">全部形象 ({options.length})</option>
        {groups.map(group => <option key={group}>{group}</option>)}
      </select>
    </div>
    <div className="grid max-h-64 grid-cols-3 gap-2 overflow-y-auto">
      {filtered.map(item => <button key={item.key} type="button" aria-pressed={value === item.key}
        onClick={() => onChange(item.key)}
        className="flex min-w-0 flex-col items-center rounded-xl border bg-slate-50 p-2 text-xs leading-4 text-slate-800 hover:border-blue-400 aria-pressed:border-blue-600 aria-pressed:bg-blue-50">
        <img loading="lazy" width={80} height={80} alt="" src={employeeAvatarImage({avatarKind:'preset',avatarImage:'',avatarPreset:item.key})} />
        {item.label}
      </button>)}
      {!filtered.length && <p className="col-span-3 py-3 text-center">没有匹配的形象</p>}
    </div>
  </section>;
}
