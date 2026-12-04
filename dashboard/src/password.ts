/** The same rules Supabase is set to enforce (docs/demo/SUPABASE.md §3); the server has the last word. */
export function passwordProblem(password: string): string | null {
  if (password.length < 10) return "Use at least 10 characters.";
  if (!/[a-z]/.test(password) || !/[A-Z]/.test(password) || !/[0-9]/.test(password)) {
    return "Use lowercase and uppercase letters and at least one digit.";
  }
  return null;
}
