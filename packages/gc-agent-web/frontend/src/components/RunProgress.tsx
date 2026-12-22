/**
 * A run's progress line ("7 of 20, about 1 h 50 left, ends around 16:40,
 * m07"), drawn again every 30 s so the time left counts down between the
 * run's writes to plan.json.
 */
import { useEffect, useState } from "react";
import { type Plan, runCard } from "../logic/run.ts";

const EVERY_MS = 30_000;

export function RunProgress({ plan }: { plan: Plan | null | undefined }) {
	const [now, setNow] = useState(Date.now());
	useEffect(() => {
		const t = setInterval(() => setNow(Date.now()), EVERY_MS);
		return () => clearInterval(t);
	}, []);
	return <>{runCard(plan, now)?.progress ?? ""}</>;
}
