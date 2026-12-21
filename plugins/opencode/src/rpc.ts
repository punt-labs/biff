import { Rpc } from '@opencode/plugin/rpc'
import { z } from 'zod'
import { request } from './mail.ts'

export const Biff = Rpc.define({
  id: 'biff',
  methods: { run: {
    input: z.strictObject({ action: request, token: z.uuidv4() }),
    output: z.strictObject({ text: z.string(), unsaved: z.boolean().optional() }),
  } },
  events: { changed: { schema: z.strictObject({ sessionID: z.string() }) } },
})
