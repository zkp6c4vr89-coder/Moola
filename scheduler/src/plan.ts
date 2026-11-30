// Which workflow (if any) a cron fire should start. Pure, so it can be tested outside the Workers runtime.
//
// Cloudflare crons run in UTC and New York shifts between UTC-5 (EST) and UTC-4 (EDT), so each
// ET job has two UTC fires an hour apart. Only the one that lands on the right New York hour
// dispatches; its twin returns null and does nothing.

export type Dispatch = { workflow: string; inputs: Record<string, string> };

export const CRON_DAYBOT_MORNING = "35 13,14 * * MON-FRI"; // 09:35 ET: 13:35 UTC in EDT, 14:35 UTC in EST
export const CRON_DAYBOT_AFTERNOON = "35 16,17 * * MON-FRI"; // 12:35 ET: 16:35 UTC in EDT, 17:35 UTC in EST
export const CRON_MOOLA_DAILY = "30 21 * * *"; // 21:30 UTC daily, no ET gate (after the close in both)

export function newYorkTime(at: Date): { weekday: string; hour: number; minute: number } {
	const parts = new Intl.DateTimeFormat("en-US", {
		timeZone: "America/New_York",
		weekday: "short",
		hour: "numeric",
		minute: "numeric",
		hourCycle: "h23",
	}).formatToParts(at);
	const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
	return { weekday: get("weekday"), hour: Number(get("hour")), minute: Number(get("minute")) };
}

// Decides from the fire TIME, not the cron string, so a cron Cloudflare reports in another
// spelling (or a day-of-week mistake like "1-5" meaning Sun-Thu) can't start or skip a run.
export function plan(_cron: string, at: Date): Dispatch | null {
	if (at.getUTCHours() === 21 && at.getUTCMinutes() === 30) {
		return { workflow: "daily.yml", inputs: { dry_run: "false" } };
	}
	const ny = newYorkTime(at);
	if (!["Mon", "Tue", "Wed", "Thu", "Fri"].includes(ny.weekday) || ny.minute !== 35) {
		return null;
	}
	if (ny.hour === 9) {
		return { workflow: "daybot.yml", inputs: { session: "morning", dry_run: "auto" } };
	}
	if (ny.hour === 12) {
		return { workflow: "daybot.yml", inputs: { session: "afternoon", dry_run: "auto" } };
	}
	return null; // the daylight-saving twin of a fire that already ran
}
