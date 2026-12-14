import logo from '@/assets/bluejay.svg';
import office from '@/assets/portraits/office-assistant.png';
import dev from '@/assets/portraits/fullstack-dev.png';
import desk from '@/assets/portraits/personal-biz-coordinator.png';

const roles = [
  [desk, '通用工作区', '上传文件，开始一次新对话'],
  [office, '企业全能办公助理', '整理会议纪要，提取待办事项'],
  [dev, '全栈代码应用开发工程师', '分析代码，定位问题并编写测试'],
];

export default function BluejayPreview({ compact = false, profile = false }) {
  return (
    <div role="img" aria-label="Bluejay 产品预览" className="w-full max-w-[1100px] rounded-2xl bg-gradient-to-br from-blue-100 to-indigo-50 p-6 text-left text-slate-900 md:p-10">
      <div className="flex items-center gap-2 text-xl font-bold"><img src={logo} alt="" width={36} />Bluejay</div>
      <div className="mb-5 mt-8 text-2xl font-semibold">{profile ? '员工档案' : '数字员工广场'}</div>
      <div className={compact ? 'grid gap-4' : 'grid gap-4 md:grid-cols-3'}>
        {(profile ? roles.slice(1, 2) : roles).map(([icon, name, task]) => (
          <div key={name} className="flex items-center gap-4 rounded-2xl bg-white p-5 shadow-sm">
            <img src={icon} alt="" width={48} />
            <div><strong className="text-sm">{name}</strong><div className="mt-1 text-xs leading-5 text-slate-600">{task}</div></div>
          </div>
        ))}
      </div>
      {profile && <div className="mt-4 rounded-2xl bg-white p-5 leading-9">岗位能力<br />会议纪要 · 文档排版 · 表格分析<br />工作流程<br />核对材料 → 整理要点 → 生成文档</div>}
    </div>
  );
}
