import Ajv, { type ValidateFunction } from "ajv";
import addFormats from "ajv-formats";
import type { JsonSchema, McpTool } from "@/lib/agent/types";

const ajv = new Ajv({ allErrors: true, strict: false, coerceTypes: false, removeAdditional: false });
addFormats(ajv);
const metadata = new Set(["$schema", "$id", "$comment", "title", "description", "default", "examples", "deprecated", "readOnly", "writeOnly"]);
const supported = new Set([
  "type", "properties", "required", "additionalProperties", "items", "enum", "const", "anyOf", "oneOf", "allOf",
  "minLength", "maxLength", "pattern", "format", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
  "multipleOf", "minItems", "maxItems", "uniqueItems", "minProperties", "maxProperties", "propertyNames",
]);
const isForbiddenField = (name: string) => /authorization|headers?|url|uri|token|api[_-]?key/i.test(name);

export class UnsupportedToolSchemaError extends Error {}

function compactDescription(value: unknown, propertyName?: string): string | undefined {
  if (typeof value !== "string") return undefined;
  const text = value.replace(/\s+/g, " ").trim();
  if (!text || (propertyName && text.toLowerCase() === propertyName.toLowerCase())) return undefined;
  return text;
}

function convertNode(input: unknown, keepDescription = false): unknown {
  if (typeof input === "boolean") return input;
  if (!input || typeof input !== "object" || Array.isArray(input)) throw new UnsupportedToolSchemaError("Tool schema node is not a JSON Schema object.");
  const source = input as Record<string, unknown>;
  for (const key of Object.keys(source)) {
    if (!metadata.has(key) && !supported.has(key)) throw new UnsupportedToolSchemaError(`Unsupported JSON Schema keyword: ${key}`);
  }
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(source)) {
    if (key === "description") { const description = keepDescription ? compactDescription(value) : undefined; if (description) result.description = description; }
    else if (["type", "required", "enum", "const", "minLength", "maxLength", "pattern", "format", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minItems", "maxItems", "uniqueItems", "minProperties", "maxProperties"].includes(key)) result[key] = value;
    else if (key === "properties") {
      if (!value || typeof value !== "object" || Array.isArray(value)) throw new UnsupportedToolSchemaError("Invalid properties schema.");
      const entries = Object.entries(value as Record<string, unknown>);
      if (entries.some(([name]) => isForbiddenField(name))) throw new UnsupportedToolSchemaError("Credential and request-routing fields are not callable tool arguments.");
      result.properties = Object.fromEntries(entries.map(([name, schema]) => [name, convertNode(schema, true)]));
    } else if (key === "additionalProperties" || key === "items" || key === "propertyNames") result[key] = convertNode(value, keepDescription);
    else if (key === "anyOf" || key === "oneOf" || key === "allOf") {
      if (!Array.isArray(value) || value.length === 0) throw new UnsupportedToolSchemaError(`Invalid ${key} schema.`);
      result[key] = value.map(child => convertNode(child, keepDescription));
    }
  }
  if (result.type === "object" && result.additionalProperties === undefined) result.additionalProperties = false;
  return result;
}

export function convertToolSchema(tool: McpTool): { type: "function"; function: { name: string; description: string; parameters: JsonSchema } } {
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(tool.name)) throw new UnsupportedToolSchemaError("Invalid MCP tool name.");
  const parameters = convertNode(tool.inputSchema) as JsonSchema;
  return { type: "function", function: { name: tool.name, description: compactDescription(tool.description) ?? tool.name, parameters } };
}

export function compileToolValidator(tool: McpTool): ValidateFunction {
  try { return ajv.compile(tool.inputSchema); }
  catch { throw new UnsupportedToolSchemaError(`Could not validate schema for ${tool.name}.`); }
}

export function validateToolArguments(tool: McpTool, args: unknown): Record<string, unknown> {
  if (!args || typeof args !== "object" || Array.isArray(args)) throw new Error("Tool arguments must be a JSON object.");
  const inspect = (value: unknown): void => {
    if (Array.isArray(value)) { value.forEach(inspect); return; }
    if (!value || typeof value !== "object") return;
    for (const [key, child] of Object.entries(value)) {
      if (isForbiddenField(key)) throw new Error("Tool arguments cannot contain credentials or request-routing fields.");
      inspect(child);
    }
  };
  inspect(args);
  const validate = compileToolValidator(tool);
  if (!validate(args)) throw new Error("Tool arguments did not match the MCP tool schema.");
  return args as Record<string, unknown>;
}

export function toProviderTools(tools: McpTool[], selectedNames?: ReadonlySet<string>) {
  const providerTools: ReturnType<typeof convertToolSchema>[] = [];
  const rejected: string[] = [];
  for (const tool of tools) {
    if (tool.name === "confirm_order" || tool.name === "place_order" || (selectedNames && !selectedNames.has(tool.name))) continue;
    try { providerTools.push(convertToolSchema(tool)); }
    catch { rejected.push(tool.name); }
  }
  return { providerTools, rejected };
}
