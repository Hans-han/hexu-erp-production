import React from 'react'
import NameReview from './NameReview.jsx'
import {CalibrationHeader} from './Calibration.jsx'
import './nameWorkspace.css'

export default function NameWorkspace({guard,go,goOrders,sample}){
 return <div className="stack nm-page" onDragOver={e=>e.preventDefault()} onDrop={e=>e.preventDefault()}>
  <CalibrationHeader view="names" go={go}/>
  <NameReview standalone workspace guard={guard} sample={sample} goOrders={goOrders}/>
 </div>
}
