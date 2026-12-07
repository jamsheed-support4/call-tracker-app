// Rules for the agents page's employee-code inputs (Create and Edit). The backend
// (app/core/employee_code.py) stays authoritative; these only guide the admin
// before a request is sent.

export const EMPLOYEE_CODE_MAX_LENGTH = 32;

// The input's `pattern` attribute. Browsers compile it as ^(?:pattern)$ with the
// `v` flag, where a literal "-" inside [...] must be escaped.
export const EMPLOYEE_CODE_PATTERN = "[A-Za-z0-9._\\-]+";

export const EMPLOYEE_CODE_FORMAT_MESSAGE =
  "Use only letters, numbers, dots (.), underscores (_) and hyphens (-), with no spaces.";

// What the input shows while the admin types or pastes: the same text in capitals
// (codes are stored uppercase; the backend uppercases again regardless).
export function toEmployeeCodeInput(value: string): string {
  return value.toUpperCase();
}
