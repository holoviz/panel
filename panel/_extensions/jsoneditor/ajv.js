import Ajv from "ajv"
import draft04 from "ajv/lib/refs/json-schema-draft-04.json"
import draft06 from "ajv/lib/refs/json-schema-draft-06.json"

export function validator() {
  const ajv = new Ajv({allErrors: true, verbose: true, schemaId: "auto", $data: true})
  ajv.addMetaSchema(draft04)
  ajv.addMetaSchema(draft06)
  return ajv
}
