import { buttonClass, fieldClass } from "./ui";

export const MAX_OUTLINE_ITEMS = 6; // mirrors MAX_OUTLINE_ITEMS in backend agents/schemas.py

interface Props {
  outline: string[];
  locked: boolean;
  onChange: (outline: string[]) => void;
}

/** The report's section headings, in order. The order of the report follows this list. */
export function PlanOutlineEditor({ outline, locked, onChange }: Props) {
  return (
    <fieldset className="mt-4">
      <legend className="mb-1 text-sm font-medium">Report outline</legend>
      {locked ? (
        <ol className="list-decimal pl-5 text-sm">
          {outline.map((item, index) => (
            <li key={index}>{item}</li>
          ))}
        </ol>
      ) : (
        <div className="space-y-2">
          {outline.map((item, index) => (
            <div key={index} className="flex gap-2">
              <label htmlFor={`outline-${index}`} className="sr-only">
                Section {index + 1}
              </label>
              <input
                id={`outline-${index}`}
                value={item}
                maxLength={120}
                onChange={(e) => onChange(outline.map((o, i) => (i === index ? e.target.value : o)))}
                className={fieldClass}
              />
              <button
                type="button"
                onClick={() => onChange(outline.filter((_, i) => i !== index))}
                className={buttonClass("secondary")}
                aria-label={`Remove section ${index + 1}`}
              >
                Remove
              </button>
            </div>
          ))}
          {outline.length < MAX_OUTLINE_ITEMS && (
            <button type="button" onClick={() => onChange([...outline, ""])} className={buttonClass("secondary")}>
              Add a section
            </button>
          )}
        </div>
      )}
    </fieldset>
  );
}
