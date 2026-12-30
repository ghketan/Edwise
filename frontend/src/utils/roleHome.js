const homes = {
  ADMINISTRATOR: '/admin',
  TEACHER: '/teacher',
  STUDENT: '/student',
  COORDINATOR: '/student-support',
};

export const roleHome = role => Object.hasOwn(homes, role) ? homes[role] : '/login';
