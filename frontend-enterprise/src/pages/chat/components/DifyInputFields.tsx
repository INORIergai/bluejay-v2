import type { DifyFormField } from '../useChatSession';

export default function DifyInputFields({
  fields,
  values,
  onChange,
}: {
  fields: DifyFormField[];
  values: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
}) {
  if (!fields.length) return null;
  return (
    <div className="mb-2 grid gap-2 rounded-xl border border-[#e3e7f1] bg-[#f8f9fc] p-3 text-xs sm:grid-cols-2">
      <p className="text-[11px] text-slate-500 sm:col-span-2">
        该 Dify 应用需要以下参数，填写后会随消息一起提交：
      </p>
      {fields.map((field) => {
        const value = values[field.variable] ?? '';
        const setValue = (next: string) => onChange({ ...values, [field.variable]: next });
        return (
          <label key={field.variable} className="flex min-w-0 flex-col gap-1 text-slate-700">
            <span className="truncate">
              {field.label}
              {field.required ? <span className="text-red-600"> *</span> : null}
            </span>
            {field.type === 'select' ? (
              <select
                aria-label={field.label}
                className="w-full rounded-lg border border-[#d9deea] bg-white px-2 py-1.5 text-xs"
                value={value}
                onChange={(event) => setValue(event.target.value)}
              >
                <option value="">请选择</option>
                {field.options.map((option) => (
                  <option key={option} value={option}>{option}</option>
                ))}
              </select>
            ) : field.type === 'paragraph' ? (
              <textarea
                aria-label={field.label}
                className="w-full rounded-lg border border-[#d9deea] bg-white px-2 py-1.5 text-xs"
                rows={2}
                value={value}
                placeholder={field.placeholder || field.hint || ''}
                maxLength={field.max_length || undefined}
                onChange={(event) => setValue(event.target.value)}
              />
            ) : (
              <input
                aria-label={field.label}
                className="w-full rounded-lg border border-[#d9deea] bg-white px-2 py-1.5 text-xs"
                type={field.type === 'number' ? 'number' : 'text'}
                value={value}
                placeholder={field.placeholder || field.hint || ''}
                maxLength={field.max_length || undefined}
                onChange={(event) => setValue(event.target.value)}
              />
            )}
            {field.hint && <span className="text-[10px] text-slate-400">{field.hint}</span>}
          </label>
        );
      })}
    </div>
  );
}
