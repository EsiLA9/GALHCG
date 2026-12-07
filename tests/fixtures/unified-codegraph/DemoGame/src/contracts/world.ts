export interface ResourceAmount { resource: string; amount: number }
export interface PaymentOptionDef { costs: ResourceAmount[] }
export interface SpotDef { id: string; purchaseOptions: PaymentOptionDef[] }
