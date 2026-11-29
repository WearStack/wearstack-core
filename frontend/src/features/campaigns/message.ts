/** What one person will receive: their first name, and always how to stop. Mirrors the server. */
export function previewMessage(message: string, fullName: string, footer: string): string {
  const first = fullName.trim().split(/\s+/)[0] || 'there'
  return `${message.replaceAll('{name}', first).trim()}\n\n${footer}`
}
