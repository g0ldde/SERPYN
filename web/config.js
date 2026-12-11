// Настройки сайта. Оба значения публичные (видны в браузере) — данные защищают правила доступа в БД, а не ключ.
// Supabase -> Project Settings -> API (Data API):
//   supabaseUrl - Project URL;
//   anonKey     - ключ anon / publishable. НЕ service_role и НЕ secret: тот даёт полный доступ к базе.
window.SERPIN_CONFIG = {
  supabaseUrl: "",
  anonKey: "",
  schema: "serpin_tg",
  refreshSeconds: 60,
};
