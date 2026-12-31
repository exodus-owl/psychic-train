/**
 * Zero-dependency JSON Schema validator for the committed `catalog-openapi.json` slice
 * (Step 3 PR 2, S3-G2). No external npm packages.
 */

export interface OpenApiDoc {
  paths: Record<string, unknown>;
  components: {
    schemas: Record<string, SchemaObj>;
  };
}

export interface SchemaObj {
  $ref?: string;
  type?: string;
  enum?: unknown[];
  const?: unknown;
  anyOf?: SchemaObj[];
  oneOf?: SchemaObj[];
  required?: string[];
  properties?: Record<string, SchemaObj>;
  additionalProperties?: boolean | SchemaObj;
  items?: SchemaObj;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  minItems?: number;
  maxItems?: number;
  pattern?: string;
}

function resolveRef(doc: OpenApiDoc, ref: string): SchemaObj {
  const prefix = "#/components/schemas/";
  if (!ref.startsWith(prefix)) throw new Error(`Unsupported $ref: ${ref}`);
  const name = ref.slice(prefix.length);
  const found = doc.components.schemas[name];
  if (!found) throw new Error(`Missing schema in catalog-openapi.json: ${name}`);
  return found;
}

export function validateAgainstSchema(
  doc: OpenApiDoc,
  schemaName: string,
  value: unknown,
): string[] {
  const root = doc.components.schemas[schemaName];
  if (!root) return [`Schema not found: ${schemaName}`];
  const errors: string[] = [];

  function check(schema: SchemaObj, val: unknown, path: string): void {
    if (schema.$ref) {
      check(resolveRef(doc, schema.$ref), val, path);
      return;
    }
    if (schema.anyOf) {
      const ok = schema.anyOf.some((branch) => {
        const sub: string[] = [];
        checkInto(branch, val, path, sub);
        return sub.length === 0;
      });
      if (!ok) errors.push(`${path}: does not match anyOf`);
      return;
    }
    if (schema.oneOf) {
      const matches = schema.oneOf.filter((branch) => {
        const sub: string[] = [];
        checkInto(branch, val, path, sub);
        return sub.length === 0;
      });
      if (matches.length !== 1) errors.push(`${path}: expected 1 oneOf match, got ${matches.length}`);
      return;
    }
    checkInto(schema, val, path, errors);
  }

  function checkInto(schema: SchemaObj, val: unknown, path: string, out: string[]): void {
    if (schema.$ref) {
      checkInto(resolveRef(doc, schema.$ref), val, path, out);
      return;
    }
    if (schema.anyOf) {
      const ok = schema.anyOf.some((branch) => {
        const sub: string[] = [];
        checkInto(branch, val, path, sub);
        return sub.length === 0;
      });
      if (!ok) out.push(`${path}: does not match anyOf`);
      return;
    }
    if (schema.const !== undefined) {
      if (val !== schema.const) out.push(`${path}: expected const ${JSON.stringify(schema.const)}, got ${JSON.stringify(val)}`);
      return;
    }
    if (schema.enum !== undefined) {
      if (!schema.enum.includes(val)) out.push(`${path}: expected one of ${JSON.stringify(schema.enum)}, got ${JSON.stringify(val)}`);
      return;
    }
    if (schema.type === "null") {
      if (val !== null) out.push(`${path}: expected null`);
      return;
    }
    if (schema.type === "boolean") {
      if (typeof val !== "boolean") out.push(`${path}: expected boolean`);
      return;
    }
    if (schema.type === "integer") {
      if (typeof val !== "number" || !Number.isInteger(val)) {
        out.push(`${path}: expected integer`);
        return;
      }
      if (schema.minimum !== undefined && val < schema.minimum) out.push(`${path}: ${val} < ${schema.minimum}`);
      if (schema.maximum !== undefined && val > schema.maximum) out.push(`${path}: ${val} > ${schema.maximum}`);
      return;
    }
    if (schema.type === "number") {
      if (typeof val !== "number" || !Number.isFinite(val)) {
        out.push(`${path}: expected number`);
        return;
      }
      if (schema.minimum !== undefined && val < schema.minimum) out.push(`${path}: ${val} < ${schema.minimum}`);
      if (schema.maximum !== undefined && val > schema.maximum) out.push(`${path}: ${val} > ${schema.maximum}`);
      return;
    }
    if (schema.type === "string") {
      if (typeof val !== "string") {
        out.push(`${path}: expected string`);
        return;
      }
      if (schema.minLength !== undefined && val.length < schema.minLength) out.push(`${path}: length < ${schema.minLength}`);
      if (schema.maxLength !== undefined && val.length > schema.maxLength) out.push(`${path}: length > ${schema.maxLength}`);
      if (schema.pattern !== undefined && !new RegExp(schema.pattern).test(val)) out.push(`${path}: does not match ${schema.pattern}`);
      return;
    }
    if (schema.type === "array") {
      if (!Array.isArray(val)) {
        out.push(`${path}: expected array`);
        return;
      }
      if (schema.minItems !== undefined && val.length < schema.minItems) out.push(`${path}: items < ${schema.minItems}`);
      if (schema.maxItems !== undefined && val.length > schema.maxItems) out.push(`${path}: items > ${schema.maxItems}`);
      if (schema.items) {
        val.forEach((item, idx) => checkInto(schema.items!, item, `${path}[${idx}]`, out));
      }
      return;
    }
    if (schema.type === "object") {
      if (val === null || typeof val !== "object" || Array.isArray(val)) {
        out.push(`${path}: expected object`);
        return;
      }
      const rec = val as Record<string, unknown>;
      for (const req of schema.required ?? []) {
        if (!(req in rec)) out.push(`${path}.${req}: missing required property`);
      }
      const props = schema.properties ?? {};
      for (const [k, v] of Object.entries(rec)) {
        if (k in props) {
          checkInto(props[k], v, `${path}.${k}`, out);
        } else if (schema.additionalProperties === false) {
          out.push(`${path}.${k}: unexpected property`);
        } else if (schema.additionalProperties && typeof schema.additionalProperties === "object") {
          checkInto(schema.additionalProperties, v, `${path}.${k}`, out);
        }
      }
    }
  }

  check(root, value, schemaName);
  return errors;
}
