import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { suggest } from "../lib/api";
import { preferPrinted } from "../lib/catalogue";
import { trailingLatinWord } from "../lib/phonetic";
import { useI18n } from "../i18n/context";

type Props = {
  value: string;
  onChange: (value: string) => void;
  /** Enter with no suggestion highlighted. */
  onEnter?: () => void;
  label: string;
  placeholder?: string;
  type?: "search" | "text";
  className?: string;
  /** Rendered inside the field row, after the input (a submit button). */
  children?: ReactNode;
  /** Printed spellings (catalogueVocabulary): offered first, in place of near spellings. */
  vocabulary?: ReadonlyMap<string, string> | null;
};

const DEBOUNCE_MS = 250;

/**
 * A text box for Telugu that also takes English letters: while the last word
 * is Latin ("ramayanam"), Telugu spellings from /api/suggest appear below it.
 * Arrow keys or a tap pick one, which replaces that word. Telugu typed with a
 * Telugu keyboard goes straight through.
 */
export function PhoneticInput({
  value,
  onChange,
  onEnter,
  label,
  placeholder,
  type = "search",
  className = "",
  children,
  vocabulary = null,
}: Props) {
  const { t, fmt } = useI18n();
  const id = useId();
  const listId = `${id}-list`;
  const inputRef = useRef<HTMLInputElement>(null);
  const [focused, setFocused] = useState(false);
  const [options, setOptions] = useState<string[]>([]);
  const [optionsFor, setOptionsFor] = useState("");
  const [active, setActive] = useState(-1);
  const [dismissed, setDismissed] = useState("");

  const trailing = trailingLatinWord(value);
  const word = trailing && trailing.word.length >= 2 ? trailing.word.toLowerCase() : "";

  useEffect(() => {
    setActive(-1);
    if (!word) {
      setOptions([]);
      setOptionsFor("");
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      suggest(word, controller.signal)
        .then((values) => {
          setOptions(preferPrinted(values, vocabulary));
          setOptionsFor(word);
        })
        .catch(() => {
          if (controller.signal.aborted) return;
          setOptions([]);
          setOptionsFor(word);
        });
    }, DEBOUNCE_MS);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [word, vocabulary]);

  const open = focused && word !== "" && optionsFor === word && options.length > 0 && dismissed !== value;

  function pick(spelling: string) {
    if (!trailing) return;
    onChange(`${value.slice(0, trailing.start)}${spelling} `);
    setOptions([]);
    setOptionsFor("");
    setActive(-1);
    inputRef.current?.focus();
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (open && event.key === "ArrowDown") {
      event.preventDefault();
      setActive((i) => (i + 1) % options.length);
    } else if (open && event.key === "ArrowUp") {
      event.preventDefault();
      setActive((i) => (i <= 0 ? options.length - 1 : i - 1));
    } else if (event.key === "Enter") {
      if (open && active >= 0) {
        event.preventDefault();
        pick(options[active]);
      } else if (onEnter) {
        event.preventDefault();
        setDismissed(value);
        onEnter();
      }
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      setDismissed(value);
    }
  }

  return (
    <div className={`phonetic ${className}`.trim()}>
      <label className="sr-only" htmlFor={id}>
        {label}
      </label>
      <div className="phonetic-row">
        <input
          ref={inputRef}
          id={id}
          className="phonetic-input"
          type={type}
          value={value}
          placeholder={placeholder}
          autoComplete="off"
          autoCorrect="off"
          autoCapitalize="off"
          spellCheck={false}
          enterKeyHint={onEnter ? "search" : "done"}
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={open}
          aria-controls={listId}
          aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined}
          onChange={(event) => {
            setDismissed("");
            onChange(event.target.value);
          }}
          onKeyDown={onKeyDown}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
        />
        {children}
      </div>
      <div className={`phonetic-pop${open ? " is-open" : ""}`} hidden={!open}>
        <p className="phonetic-hint" aria-hidden="true">
          {fmt(t.phonetic.hint, word)}
        </p>
        <ul id={listId} role="listbox" aria-label={fmt(t.phonetic.listLabel, word)} className="phonetic-list">
          {open
            ? options.map((option, index) => (
                <li
                  key={option}
                  id={`${listId}-${index}`}
                  role="option"
                  aria-selected={index === active}
                  className={`phonetic-option${index === active ? " is-active" : ""}`}
                  lang="te"
                  // Keep focus in the input (a blur would close the list before the click).
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => pick(option)}
                  onMouseEnter={() => setActive(index)}
                >
                  {option}
                </li>
              ))
            : null}
        </ul>
      </div>
    </div>
  );
}
