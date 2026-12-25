import { Rpc } from '@opencode/plugin/rpc'
import { z } from 'zod'
import { request } from './mail.ts'

const diagnostic = z.strictObject({
  bound: z.boolean(),
  fresh: z.boolean(),
  wake: z.boolean(),
  delivery: z.enum(['push', 'stale', 'offline']),
})
export type Diagnostic = z.infer<typeof diagnostic>

export const Biff = Rpc.define({
  id: 'biff',
  methods: {
    diagnostic: {
      input: z.strictObject({ sessionID: z.string().regex(/^[A-Za-z0-9_-]{1,128}$/) }),
      output: diagnostic,
    },
    displayed: {
      input: z.strictObject({
        sessionID: z.string().regex(/^[A-Za-z0-9_-]{1,128}$/),
        token: z.uuidv4(),
        receipt: z.uuidv4(),
      }),
      output: z.boolean(),
    },
    canResume: {
      input: z.strictObject({ profile: z.uuidv4() }),
      output: z.boolean(),
    },
    run: {
      input: z.strictObject({
        action: request,
        token: z.uuidv4(),
        profile: z.uuidv4().optional(),
        columns: z.int().min(16).max(1024).optional(),
      }),
      output: z.strictObject({
        text: z.string(),
        unsaved: z.boolean().optional(),
        display: z.strictObject({ receipt: z.uuidv4(), messageID: z.string() }).optional(),
      }),
    },
  },
  events: { changed: { schema: z.strictObject({ sessionID: z.string() }) } },
})
