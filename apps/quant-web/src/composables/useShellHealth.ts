import { inject, provide, type InjectionKey, type Ref } from 'vue'
import { readWorkstationHealth, type RuntimeHealthResponse } from '@/api/runtime'
import { useWorkstationRead } from './useWorkstationRead'

const shellHealth: InjectionKey<ReturnType<typeof useWorkstationRead<RuntimeHealthResponse>>> = Symbol('shell-health')

export function provideShellHealth(enabled: Readonly<Ref<boolean>>) {
  const health = useWorkstationRead(readWorkstationHealth, enabled)
  provide(shellHealth, health)
  return health
}

export function useShellHealth() {
  return inject(shellHealth, () => useWorkstationRead(readWorkstationHealth), true)
}
