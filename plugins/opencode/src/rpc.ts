import { Rpc } from '@opencode/plugin/rpc'
import { z } from 'zod'
import { request } from './mail.ts'

export const Biff = Rpc.define({
  id: 'biff',
  methods: { run: { input: request, output: z.strictObject({ text: z.string() }) } },
  events: {},
})
