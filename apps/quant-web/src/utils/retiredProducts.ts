import { RETIRED_PRODUCTS } from '../generated/retiredProducts.ts'

const retiredProducts: ReadonlySet<string> = new Set(RETIRED_PRODUCTS)

export function isRetiredProduct(product: string): boolean {
  return retiredProducts.has(product.trim().toLowerCase())
}
