import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';

export const server = setupServer(
  // The shell asks for it on every view; most tests run without a chat, like most servers.
  http.get('/api/chat/status', () => HttpResponse.json({ enabled: false })),
  // Most people have no bots connected.
  http.get('/api/bots', () => HttpResponse.json({ bots: [], mcp_path: '/mcp' })),
  http.get('/api/bot-proposals', () => HttpResponse.json({ proposals: [] })),
);
