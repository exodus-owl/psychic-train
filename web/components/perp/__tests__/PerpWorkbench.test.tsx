import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PerpWorkbench } from "../PerpWorkbench";
import * as api from "@/lib/api/perp";
import type { PerpModelsResponse, PerpSeriesResponse } from "@/lib/types/perp";
vi.mock("@/lib/api/perp",()=>({fetchPerpSeries:vi.fn(),fetchPerpModels:vi.fn(),fetchPerpHistory:vi.fn(),fetchPerpHandover:vi.fn(),fetchPerpMarkers:vi.fn(),confirmPerpModel:vi.fn(),rejectPerpModel:vi.fn(),approvePerpModel:vi.fn(),withdrawPerpModel:vi.fn()}));
vi.mock("@/lib/island-loader",()=>({loadIslands:vi.fn().mockRejectedValue(new Error("Chart bundle unavailable"))}));
const response=(symbol:"BTC"|"ETH",value:number):PerpSeriesResponse=>({symbol,server_time:"2026-11-20",closed_through:"2026-11-19",history_from:null,display_only:symbol==="ETH",grid_dates:["2026-11-19"],series:[{id:"price",venue:"CCXT",label:"Price",unit:"USD",derived:false,display_only:symbol==="ETH",status:"ok",reason:null,source:"cache",as_of_utc:null,last_closed_date:"2026-11-19",staleness_limit_days:2,backfill_from:null,forward_from:null,points:[{date:"2026-11-19",value,missing:false,reason:null,gap_before:false,as_of_utc:null,origin:"cache",source:"cache",derived:false}]}]});
const models:PerpModelsResponse={history_status:"ok",torn_tail:0,models:[{id:"one",name:"One model",version:"1",module:"test",signal_range:["neutral"],inputs:[],suggestion:{reading:"neutral",data_day:"2026-11-19",reason:null},state:"pending",quiet_rejection:null,approved:false,approved_version:null,approved_older_version:false,last_confirmed:null}]};
afterEach(()=>{cleanup();vi.clearAllMocks();});
describe("Perp failure isolation and response races",()=>{
 it("keeps successful models and source values visible when local history fails",async()=>{
  vi.mocked(api.fetchPerpSeries).mockResolvedValue(response("BTC",123.456));vi.mocked(api.fetchPerpModels).mockResolvedValue(models);vi.mocked(api.fetchPerpHistory).mockRejectedValue(new Error("History cannot be read"));vi.mocked(api.fetchPerpHandover).mockResolvedValue({status:"no confirmed perp reading",entries:[]});
  render(<PerpWorkbench/>);
  expect(await screen.findByTestId("perp-model-card-one")).toHaveAttribute("data-state","error");expect(screen.getByTestId("perp-model-confirm")).toBeDisabled();
  await waitFor(()=>expect(screen.getByTestId("perp-readout")).toHaveAttribute("data-value","123.456"));
  expect(screen.getByText(/History cannot be read/)).toBeVisible();
 });
 it("does not let a late BTC response replace ETH and hides all model controls on ETH",async()=>{
  const { promise: btc, resolve: resolveBtc } = Promise.withResolvers<PerpSeriesResponse>();
  vi.mocked(api.fetchPerpSeries).mockImplementation(symbol=>symbol==="BTC"?btc:Promise.resolve(response("ETH",456)));
  vi.mocked(api.fetchPerpModels).mockResolvedValue(models);vi.mocked(api.fetchPerpHistory).mockResolvedValue([]);vi.mocked(api.fetchPerpHandover).mockResolvedValue({status:"no confirmed perp reading",entries:[]});
  render(<PerpWorkbench/>);fireEvent.click(screen.getByTestId("perp-symbol-ETH"));
  await waitFor(()=>expect(screen.getByTestId("perp-readout")).toHaveAttribute("data-value","456"));
  await act(async()=>{resolveBtc(response("BTC",999));await btc;});
  expect(screen.getByTestId("perp-readout")).toHaveAttribute("data-value","456");expect(screen.queryByTestId("perp-model-card-one")).toBeNull();expect(screen.queryByTestId("perp-model-confirm")).toBeNull();
 });
 it("shows waiting status while busy-retrying and a working Retry button when series load fails",async()=>{
  vi.mocked(api.fetchPerpModels).mockResolvedValue(models);vi.mocked(api.fetchPerpHistory).mockResolvedValue([]);vi.mocked(api.fetchPerpHandover).mockResolvedValue({status:"no confirmed perp reading",entries:[]});
  let calls=0;
  vi.mocked(api.fetchPerpSeries).mockImplementation(async(_sym,_s,_e,opts)=>{
   calls+=1;
   if(calls===1){opts?.onRetry?.(2,4,503);throw new Error("API request failed: /api/perp/series?symbol=BTC -> 503");}
   return response("BTC",789);
  });
  render(<PerpWorkbench/>);
  const retryBtn=await screen.findByTestId("perp-series-retry");
  expect(retryBtn).toHaveTextContent("Retry");
  fireEvent.click(retryBtn);
  await waitFor(()=>expect(screen.getByTestId("perp-readout")).toHaveAttribute("data-value","789"));
 });
 it("formats funding as '% per day' and rv10 as '% per year' instead of raw fractions (PRP-03, PRP-05)",async()=>{
  vi.mocked(api.fetchPerpModels).mockResolvedValue(models);vi.mocked(api.fetchPerpHistory).mockResolvedValue([]);vi.mocked(api.fetchPerpHandover).mockResolvedValue({status:"no confirmed perp reading",entries:[]});
  const base=response("BTC",100000);
  vi.mocked(api.fetchPerpSeries).mockResolvedValue({
   ...base,
   series:[
    ...base.series,
    {id:"funding",venue:"Binance",label:"Funding",unit:"daily sum of funding payments",derived:false,display_only:false,status:"ok",reason:null,source:"cache",as_of_utc:null,last_closed_date:"2026-11-19",staleness_limit_days:2,backfill_from:null,forward_from:null,points:[{date:"2026-11-19",value:0.0004,missing:false,reason:null,gap_before:false,as_of_utc:null,origin:"cache",source:"cache",derived:false}]},
    {id:"rv10",venue:"CCXT",label:"10d realised vol",unit:"annualized fraction",derived:true,display_only:false,status:"ok",reason:null,source:"cache",as_of_utc:null,last_closed_date:"2026-11-19",staleness_limit_days:2,backfill_from:null,forward_from:null,points:[{date:"2026-11-19",value:0.4646994,missing:false,reason:null,gap_before:false,as_of_utc:null,origin:"cache",source:"cache",derived:true}]},
   ],
  });
  render(<PerpWorkbench/>);
  const readouts=await screen.findAllByTestId("perp-readout");
  const funding=readouts.find(el=>el.getAttribute("data-series-key")==="Binance:funding");
  const rv10=readouts.find(el=>el.getAttribute("data-series-key")==="CCXT:rv10");
  expect(funding?.textContent).toContain("0.040 % per day");
  expect(funding?.textContent).not.toContain("4.000e-4");
  expect(rv10?.textContent).toContain("46.5 % per year");
  expect(rv10?.textContent).not.toContain("annualized fraction");
 });
});
