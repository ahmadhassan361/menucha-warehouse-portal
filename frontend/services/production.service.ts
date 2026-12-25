import api from '@/lib/api';

export type ProductionKind = 'stamp' | 'engraving' | 'binding' | 'other';
export type ProductionStage = 'waiting' | 'in_progress' | 'ready' | 'cancelled';

export interface ProductionJob {
  id: number;
  kind: ProductionKind;
  kind_display: string;
  stage: ProductionStage;
  stage_display: string;
  qty: number;
  instructions: string;
  notes: string;
  due_date: string | null;
  days_waiting: number;
  created_at: string;
  ready_at: string | null;
  created_by: string | null;
  order_id: number;
  order_number: string;
  customer_name: string;
  order_status: string;
  bin_label: string | null;
  item_id: number;
  sku: string;
  title: string;
  image_url: string | null;
  category: string;
  /** True when everything else in the order is done and only this is holding it up */
  blocking_only: boolean;
  /** Has it been ordered from the maker/supplier yet */
  ordered_from_supplier: boolean;
  ordered_at: string | null;
  supplier: string;
  /** Short phrase: what this job is blocked on */
  waiting_on: string;
  /** One actionable line, instead of a bare "Waiting" */
  status_summary: string;
}

export interface ProductionStats {
  open_jobs: number;
  waiting: number;
  in_progress: number;
  ready_today: number;
  stamps: number;
  engraving: number;
  binding: number;
  other: number;
  orders_held: number;
}

export const productionService = {
  async getJobs(params?: { stage?: string; kind?: string }): Promise<ProductionJob[]> {
    const response = await api.get('/production', { params });
    return response.data;
  },

  async getStats(): Promise<ProductionStats> {
    const response = await api.get('/production/stats');
    return response.data;
  },

  /** Update what a special order is waiting on, and whether it's been ordered */
  async updateJob(jobId: number, fields: {
    stage?: ProductionStage;
    waiting_on?: string;
    supplier?: string;
    notes?: string;
    instructions?: string;
    due_date?: string;
    ordered_from_supplier?: boolean;
  }) {
    const response = await api.patch(`/production/${jobId}/update`, fields);
    return response.data;
  },

  async setStage(jobId: number, stage: ProductionStage, notes?: string) {
    const response = await api.post(`/production/${jobId}/stage`, { stage, notes: notes || '' });
    return response.data;
  },

  async markReady(jobId: number) {
    const response = await api.post(`/production/${jobId}/ready`, {});
    return response.data;
  },

  /** Ship the rest of the order now; the production item follows as a later shipment */
  async shipWithout(orderId: number) {
    const response = await api.post(`/orders/${orderId}/ship-without-production`, {});
    return response.data;
  },

  async sendToProduction(payload: {
    item_id: number;
    qty?: number;
    kind?: ProductionKind;
    instructions?: string;
    notes?: string;
  }) {
    const response = await api.post('/production/send', payload);
    return response.data;
  },
};
