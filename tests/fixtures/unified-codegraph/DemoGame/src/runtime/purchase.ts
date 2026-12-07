import { PaymentOptionDef } from '../contracts/world';
export function canPurchase(options: PaymentOptionDef[], has: (resource: string, amount: number) => boolean) {
  return options.some(option => option.costs.every(cost => has(cost.resource, cost.amount)));
}
