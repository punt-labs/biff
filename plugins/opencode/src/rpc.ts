import { Rpc } from '@opencode/plugin/rpc'
import { z } from 'zod'
import { request } from './mail.ts'

export const Biff = Rpc.define({
  id: 'biff',
  methods: {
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
      output: z.strictObject({ text: z.string(), unsaved: z.boolean().optional() }),
    },
  },
  events: { changed: { schema: z.strictObject({ sessionID: z.string() }) } },
})
