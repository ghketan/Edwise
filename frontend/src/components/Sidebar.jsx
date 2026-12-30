import { showModels } from '../features';
import React from 'react';
import { NavLink } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import {
  LayoutDashboard,
  CalendarCheck,
  Award,
  BarChart3,
  Users,
  Settings,
  ShieldCheck,
  BrainCircuit,
  BookOpen,
  Sparkles,
  UserCheck,
  Activity,
  FileUp,
  ListChecks,
} from 'lucide-react';

export default function Sidebar() {
  const { role } = useAuth();

  const supportLink = { to: '/student-support', label: 'Student Support', icon: ListChecks };
  const weeklyLink = { to: '/student-support/weekly-review', label: 'Weekly Review', icon: BarChart3 };

  const adminLinks = [
    { to: '/admin', label: 'Overview', icon: LayoutDashboard },
    { to: '/admin/users', label: 'User Accounts', icon: UserCheck },
    { to: '/admin/setup', label: 'Classes & Teachers', icon: Settings },
    { to: '/admin/roster', label: 'Student Rosters', icon: Users },
    { to: '/admin/imports', label: 'School Imports', icon: FileUp },
    supportLink,
    weeklyLink,
    { to: '/admin/rules', label: 'Recommendation Rules', icon: Sparkles },
    { to: '/admin/models', label: 'ML Model Registry', icon: BrainCircuit },
    { to: '/admin/audit', label: 'Audit Trail', icon: ShieldCheck },
  ];

  const teacherLinks = [
    { to: '/teacher', label: 'Teacher Dashboard', icon: LayoutDashboard },
    { to: '/teacher/attendance', label: 'Attendance Entry', icon: CalendarCheck },
    { to: '/teacher/marks', label: 'Exams & Marks', icon: Award },
    { to: '/teacher/assignments', label: 'Assignments', icon: BookOpen },
    { to: '/teacher/analytics', label: 'Analytics & Reports', icon: BarChart3 },
    supportLink,
  ];

  const studentLinks = [
    { to: '/student', label: 'Academic Overview', icon: LayoutDashboard },
    { to: '/student/assignments', label: 'Assignments', icon: BookOpen },
  ];

  const links =
    role === 'ADMINISTRATOR'
      ? adminLinks.filter(link => showModels || !['/admin/models', '/admin/rules'].includes(link.to))
      : role === 'TEACHER'
      ? teacherLinks
      : role === 'COORDINATOR'
      ? [supportLink, weeklyLink]
      : studentLinks;

  return (
    <aside className="w-full md:w-64 shrink-0 bg-sidebar-surface md:rounded-2xl shadow-[0_8px_32px_rgba(12,40,54,0.35)] my-0 md:my-4 p-3 md:p-4 flex flex-col justify-between text-slate-300 border border-slate-700/40">
      <div>
        <div className="px-3 mb-3 text-[10px] font-bold uppercase tracking-wider text-secondary-fixed-dim">
          {role} Workspace
        </div>
        <nav className="flex flex-wrap md:flex-col gap-1 md:space-y-1">
          {links.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={['/admin', '/teacher', '/student', '/student-support'].includes(item.to)}
                className={({ isActive }) =>
                  `flex items-center gap-2.5 md:gap-3 px-3 py-2 md:py-2.5 rounded-xl text-xs font-medium transition-all ${
                    isActive
                      ? 'bg-primary-container text-white shadow-[0_0_16px_rgba(79,70,229,0.45)] font-semibold'
                      : 'text-slate-300 hover:bg-white/10 hover:text-white'
                  }`
                }
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>
      </div>

      {showModels && <p className="text-xs text-slate-300">Demonstration models enabled</p>}
    </aside>
  );
}
