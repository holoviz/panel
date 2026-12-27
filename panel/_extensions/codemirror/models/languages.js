import {LanguageDescription, StreamLanguage} from "@codemirror/language"
import aliases from "./aliases.json"
import filenames from "./filenames.json"
export {createLanguages} from "./catalog.mjs"

const patterns = filenames.map(([name, pattern]) => [name, new RegExp(pattern, "i")])

export function detect(filename, languages) {
  const file = filename.split(/[\\/]/).pop()
  return patterns.find(([, pattern]) => pattern.test(file))?.[0] ??
    LanguageDescription.matchFilename(languages, file)?.name.toLowerCase() ?? "text"
}

export function normalizeLanguage(name) {
  name = name.toLowerCase().replace(/^ace\/mode\//, "")
  return Object.hasOwn(aliases, name) ? aliases[name] : name
}

export async function language(name, languages, load) {
  name = normalizeLanguage(name)
  if (["", "text", "plaintext", "plain_text"].includes(name)) return []
  if (name === "glsl") return StreamLanguage.define((await load("legacy-clike")).shader)
  const description = LanguageDescription.matchLanguageName(languages, name, false)
  if (description) return description.load()
  console.warn(`No CodeMirror mode for '${name}', using plain text.`)
  return []
}
