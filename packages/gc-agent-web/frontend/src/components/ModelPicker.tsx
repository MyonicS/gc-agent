/**
 * The model picker, as Claude's web app has it: a quiet "GLM-5.3-flash ▾" in the
 * message box, beside Send. It opens a menu of every model models.toml
 * offers, by its label if it has one, each with what it is for and a check on the one in use; below, the
 * thinking level, for a model that has one; then the subagents' models (
 * models.toml's [roles], and on the test model, test for all). The new
 * campaign's page uses the same picker.
 */
import { LEVELS, modelLine, modelName, modelNote, type Models } from "../logic/models.ts";
import { rolesLine } from "../logic/settings.ts";
import { Menu } from "./Menu.tsx";

interface Props {
	models: Models;
	model: string;                    // the one in use (or picked, on the new campaign's page)
	level: string | null;             // its thinking level; null: none
	onPick: (model: string, level: string | null) => void;   // level null: the model's own
	disabled?: string | null;         // why it can't be changed now (the agent works), or nothing
	up?: boolean;
	align?: "left" | "right";         // the menu's edge under the button
	note?: string;                    // a line at the menu's end
}

export function ModelPicker({ models, model, level, onPick, disabled, up = false, align = "right", note }: Props) {
	const own = models.thinking[model] ?? null;
	const shown = modelLine(model, level, models);
	if (disabled) {
		return <span className="model-button muted small" title={disabled}>{shown}</span>;
	}
	return (
		<Menu up={up} align={align} buttonClass="model-button" title={`Model: ${shown}; change it`}
			button={<>{shown} <span className="caret-down">▾</span></>}>
			{(close) => (
				<div className="model-menu">
					{Object.keys(models.thinking).map((m) => (
						<button type="button" key={m} role="menuitemradio" aria-checked={m === model} className={m === model ? "on" : ""}
							onClick={() => { if (m !== model) onPick(m, null); close(); }}>
							<span className="model-name">
								<strong>{modelName(models, m)}</strong>
								{modelNote(models, m) && <span className="muted small">{modelNote(models, m)}</span>}
							</span>
							<span className="check" aria-hidden="true">{m === model ? "✓" : ""}</span>
						</button>
					))}
					{own && (
						<>
							<hr />
							<div className="small muted model-levels-label">Thinking</div>
							<div className="model-levels">
								{LEVELS.map((l) => (
									<button type="button" key={l} role="menuitemradio" aria-checked={(level ?? own) === l}
										className={(level ?? own) === l ? "on" : ""} onClick={() => { onPick(model, l); close(); }}>
										{l}{l === own ? "*" : ""}
									</button>
								))}
							</div>
							<div className="small muted">* {modelName(models, model)}'s own level</div>
						</>
					)}
					{rolesLine(models, model) && <><hr /><div className="small muted model-roles">{rolesLine(models, model)}; set for the lab in models.toml</div></>}
					{note && <><hr /><div className="small muted">{note}</div></>}
				</div>
			)}
		</Menu>
	);
}
