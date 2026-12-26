export const teamBase = typeof window === "undefined" ? "" : window.location.pathname.match(/^\/p\/\d+(?=\/|$)/)?.[0] ?? "";
export const engine = () => teamBase ? sessionStorage.getItem(teamBase) ?? "default" : "default";
if (teamBase && !localStorage.getItem("hercules.locale")) localStorage.setItem("hercules.locale", "zh-CN");
