import { PaymentOptionDef } from '../contracts/world';
import { changeDefinition } from '../authoring/edit';
import { PackWorkingCopy } from '../authoring/working-copy';
export function editPayment(copy: PackWorkingCopy, options: PaymentOptionDef[]) {
  return changeDefinition(copy, 'world/spots.json', JSON.stringify(options));
}
