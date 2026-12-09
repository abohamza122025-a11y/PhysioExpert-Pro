"""قواعد الـ Ultrasound وTENS القديمة للبروتوكولات."""
import os
import re
import math
import base64
import pandas as pd
from functools import wraps
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, abort, session, jsonify
from sqlalchemy import text, inspect, func
from html import escape as html_escape
from html.parser import HTMLParser
from markupsafe import escape
from io import BytesIO
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from google import genai
from google.genai import types
import json
import secrets
import hmac
import nh3
import billing
import password_reset
from diagnosis_names import display_title, english_for
import paymob
from billing import (PRICE_REGULAR_EGP, PRICE_STUDENT_EGP, EXTRA_PRINT_EGP,
                     INCLUDED_PRINTS, subscription_price, print_decision)
from flask_mail import Message as MailMessage




NONE3 = ("None", "None", "None")


US_RULES = {
    "Adhesive Capsulitis": (
        "Therapeutic Ultrasound (Continuous - thermal)",
        "1 MHz | Continuous | 1.0-1.5 W/cm2 | 5-8 min over the capsule with the arm in stretch position | 3-5 sessions/week",
        "Increase capsular extensibility before stretching/mobilization in the stiff stage. In the painful/irritable stage use Pulsed 20% at 0.5-0.8 W/cm2 instead."),
    "Knee Osteoarthritis": (
        "Therapeutic Ultrasound (Optional adjunct)",
        "3 MHz (1 MHz if deep) | Pulsed 20% for flare-ups, Continuous for chronic stiffness | 0.8-1.0 W/cm2 | 5-8 min over the joint line | 3x/week",
        "Short-term pain and stiffness relief to enable exercise. Evidence is limited; exercise remains the core treatment."),
    "Low Back Pain (Mechanical)": (
        "IR Lamp / Ultrasound (optional)",
        "1 MHz | Continuous | 1.0-1.5 W/cm2 | 5-8 min per paraspinal area | 3x/week for 2-3 weeks maximum",
        "Reduce muscle guarding before exercise. Weak evidence, not a stand-alone treatment. Rule out red flags first."),
    "Carpal Tunnel Syndrome": (
        "Therapeutic Ultrasound (Pulsed)",
        "3 MHz | Pulsed 20% | 0.8-1.0 W/cm2 | 5 min over the volar wrist (small head) | 3-5x/week for 2-3 weeks",
        "Reduce inflammation and median nerve irritation. Combine with night splinting and nerve gliding."),
    "Lateral Epicondylitis": (
        "Therapeutic Ultrasound (Pulsed)",
        "3 MHz | Pulsed 20% (acute) or Continuous 1.0 W/cm2 (chronic) | 0.8-1.0 W/cm2 pulsed | 5 min over the common extensor origin | 3x/week",
        "Stimulate tendon repair and reduce pain. Adjunct to eccentric loading, which is the primary treatment."),
    "Stroke (Hemiplegia)": (
        "Therapeutic Ultrasound (Adjunct)",
        "1 MHz | Pulsed 20-50% (painful shoulder) or Continuous (tight tissue) | 0.5-1.0 W/cm2 | 5-8 min per area | 3-5x/week | Reduce dose over areas with impaired sensation",
        "Adjunct for hemiplegic shoulder pain and periarticular tightness before stretching. Evidence is limited."),
    "Bell's Palsy": (
        "Not indicated",
        "Do not apply ultrasound over the face",
        "Use facial exercises and electrical stimulation as per protocol."),
    "Cerebral Palsy (Spastic)": (
        "Not routinely indicated",
        "Avoid over open growth plates; the child may not report excessive heat",
        "Prefer stretching, positioning and NDT-based handling."),
    "Sciatica": (
        "Hot Pack / Ultrasound (optional)",
        "1 MHz | Continuous | 1.0-1.5 W/cm2 | 5-8 min over the gluteal/paraspinal muscle belly | 3x/week | Do not treat over the spinal canal or directly over the irritated nerve root",
        "Reduce muscle guarding before nerve gliding. Adjunct only."),
    "Ankle Sprain": (
        "Therapeutic Ultrasound (Pulsed - subacute)",
        "3 MHz | Pulsed 20% | 0.5-1.0 W/cm2 | 3-5 min over the injured ligament | Start after 48-72 h | 3-5x/week",
        "Support tissue healing in the subacute stage. Avoid thermal (continuous) doses in the acute stage."),
    "Plantar Fasciitis": (
        "Therapeutic Ultrasound / Shockwave (ESWT)",
        "3 MHz | Pulsed 20% at 0.8 W/cm2 (acute) or Continuous 1.0-1.5 W/cm2 (chronic) | 5 min over the medial calcaneal origin | 3x/week",
        "Reduce pain and improve fascia extensibility before stretching. Consider ESWT for chronic cases (more than 6 months)."),
    "Neck Pain (Cervical Spondylosis)": (
        "Hot Pack / Ultrasound (optional)",
        "3 MHz | Continuous | 1.0 W/cm2 | 5 min over the upper trapezius | 3x/week | Never over the anterior neck (thyroid/carotid)",
        "Reduce muscle tension before mobilization and chin-tuck exercises. Adjunct (weak evidence)."),
    "Rotator Cuff Tendinitis": (
        "Therapeutic Ultrasound (Pulsed to Continuous)",
        "1 MHz (3 MHz in thin patients) | Acute: Pulsed 20% at 0.5-1.0 W/cm2 | Chronic: Continuous 1.0-1.5 W/cm2 | 5-8 min | 3-5x/week",
        "Promote tendon healing and pain relief. Adjunct to progressive strengthening."),
    "Patellofemoral Pain Syndrome": (
        "Ice / Ultrasound not a primary modality",
        "Little evidence for ultrasound here. If used: 3 MHz | Pulsed 20% | 0.5-0.8 W/cm2 | 3-5 min around the patellar retinaculum",
        "Prioritise VMO/hip strengthening, taping and load management."),
    "Guillain-Barre Syndrome": (
        "Not indicated",
        "Avoid: sensory loss and autonomic instability increase burn risk",
        "Focus on positioning, PROM to AAROM and fatigue management."),
    "Multiple Sclerosis": (
        "Not indicated",
        "Avoid thermal modalities including continuous ultrasound: heat can worsen symptoms (Uhthoff phenomenon)",
        "Use cooling strategies and energy conservation."),
    "Rheumatoid Arthritis": (
        "Ultrasound (caution)",
        "Never over acutely inflamed joints | Stable joints only: 3 MHz | Pulsed 20% | 0.5 W/cm2 | 3-5 min per small joint",
        "Paraffin wax and gentle ROM for stiffness. Ultrasound is optional."),
    "Scoliosis": (
        "None", "None",
        "None"),
    "Achilles Tendinitis": (
        "Therapeutic Ultrasound (Pulsed)",
        "3 MHz | Pulsed 20% | 0.5-1.0 W/cm2 | 3-5 min along the tendon | 3x/week",
        "Adjunct for pain and tendon healing. Eccentric heel drops are the primary treatment."),
    "Fibromyalgia": (
        "Not indicated",
        "No proven benefit for ultrasound",
        "Use heat, TENS and low-impact aerobic exercise."),
    "Meniscus Tear": (
        "Therapeutic Ultrasound (Optional, subacute)",
        "3 MHz | Pulsed 20% | 0.5-1.0 W/cm2 | 5 min over the joint line | Avoid during acute swelling",
        "Pain relief and healing support. Evidence is limited."),
    "ACL Reconstruction": (
        "Not indicated (early post-op)",
        "Avoid while the wound or swelling is present | Later (6+ weeks, wound healed) optional: 3 MHz | Pulsed 20% | 0.5 W/cm2 over painful graft-site tendon",
        "Use cryotherapy and NMES in the early phase."),
    "Piriformis Syndrome": (
        "Therapeutic Ultrasound (Continuous - deep)",
        "1 MHz | Continuous | 1.0-1.5 W/cm2 | 8-10 min over the piriformis belly, then stretch | 3x/week | Keep the head moving, avoid prolonged dwell over the sciatic nerve",
        "Relax the piriformis to reduce sciatic nerve compression."),
    "Thoracic Outlet Syndrome": (
        "Ultrasound (optional)",
        "3 MHz | Continuous | 1.0 W/cm2 | 5 min over the upper trapezius/pectoralis minor | Never over the anterior neck",
        "Relax muscles before scalene and pectoral stretching. Adjunct only."),
    "De Quervain's Tenosynovitis": (
        "Therapeutic Ultrasound (Pulsed)",
        "3 MHz | Pulsed 20% | 0.5-1.0 W/cm2 | 3-5 min over the first dorsal compartment | 3-5x/week for 2-3 weeks",
        "Reduce inflammation of the APL/EPB tendon sheath alongside thumb spica splinting."),
    "Temporomandibular Joint Dysfunction": (
        "Therapeutic Ultrasound (Pulsed - optional)",
        "3 MHz | Pulsed 20% | 0.5-0.8 W/cm2 | 3-5 min over the masseter/lateral TMJ (small head) | Keep away from the eyes and ear",
        "Reduce pain and muscle tension before Rocabado exercises."),
    "Parkinson's Disease": NONE3,
    "Spinal Cord Injury (Paraplegia)": (
        "Not indicated",
        "Avoid over insensate areas (burn risk)",
        "Focus on transfers, strengthening and skin protection."),
    "Traumatic Brain Injury": NONE3,
    "Peripheral Neuropathy": (
        "Not indicated",
        "Avoid thermal modalities over areas of lost sensation (burn risk)",
        "Balance training, foot care and TENS if painful."),
    "Duchenne Muscular Dystrophy": NONE3,
    "Spina Bifida": (
        "Not indicated",
        "Avoid over insensate skin in children",
        "Gait training, positioning and NMES as per protocol."),
    "Torticollis": (
        "Not indicated",
        "Not used in infants",
        "Gentle SCM stretching, positioning and tummy time."),
    "Osgood-Schlatter Disease": (
        "Contraindicated",
        "Do not apply over the open tibial growth plate",
        "Ice, load management and quadriceps/hamstring flexibility."),
    "Chronic Obstructive Pulmonary Disease": NONE3,
    "Myocardial Infarction (Post-Op)": NONE3,
    "Cystic Fibrosis": (
        "Airway clearance (Flutter / PEP)",
        "Device-based: 10-15 breaths per set, 3-4 sets, followed by huffing and cough | 1-2x/day",
        "Mucus clearance. Ultrasound is not used."),
    "Lymphedema": (
        "Not indicated",
        "Avoid thermal ultrasound over a lymphedematous limb",
        "Complete decongestive therapy: compression, drainage and exercise."),
    "Burn Injury": (
        "Not indicated",
        "Avoid over burned or insensate skin",
        "Pain control, positioning and early ROM to prevent contracture."),
    "Pressure Ulcer": (
        "Therapeutic Ultrasound (Adjunct - low evidence)",
        "3 MHz | Pulsed 20% | 0.5 W/cm2 | 3-5 min on intact periwound skin only | Not over infected or necrotic tissue",
        "Adjunct for wound healing. Offloading and positioning remain the priority."),
    "Shin Splints": (
        "Therapeutic Ultrasound (Optional)",
        "3 MHz | Pulsed 20% | 0.5-1.0 W/cm2 | 3-5 min along the posteromedial tibial border | Avoid if a stress fracture is suspected",
        "Pain relief only. Load management is the primary treatment."),
    "Groin Strain": (
        "Therapeutic Ultrasound (Pulsed - subacute)",
        "1 MHz | Pulsed 20% at 1.0 W/cm2 (subacute) or Continuous 1.0-1.5 W/cm2 (chronic) | 5-8 min over the adductors | 3x/week | Keep away from the genital area",
        "Promote healing and extensibility before progressive adductor loading."),
    "Hamstring Strain": (
        "Therapeutic Ultrasound (Optional, subacute)",
        "1 MHz | Pulsed 20% at 1.0 W/cm2 (subacute) or Continuous 1.0-1.5 W/cm2 (chronic tightness) | 5-8 min | 3x/week | Avoid in the first 48-72 h (hematoma)",
        "Support healing and extensibility before eccentric loading."),
    "Bankart Repair": (
        "Not indicated (early post-op)",
        "Avoid during immobilization and wound healing",
        "Follow the surgeon's protocol: pendulums, then progressive closed-chain work."),
    "Total Knee Arthroplasty": (
        "Not indicated over the prosthesis",
        "Avoid thermal ultrasound over cemented implants and the early post-op knee",
        "Cryotherapy, NMES and early ROM."),
    "Total Hip Arthroplasty": (
        "Not indicated over the prosthesis",
        "Avoid thermal ultrasound over cemented implants and the early post-op hip",
        "Follow hip precautions, abductor strengthening and gait training."),
    "Bicipital Tendinitis": (
        "Therapeutic Ultrasound (Pulsed)",
        "3 MHz | Pulsed 20% (acute) or Continuous 1.0 W/cm2 (chronic) | 0.8-1.0 W/cm2 pulsed | 3-5 min over the bicipital groove | 3x/week",
        "Reduce pain and inflammation. Adjunct to graded strengthening."),
    "Spondylolisthesis": (
        "Hot Pack",
        "15-20 min over the lumbar paraspinals | Ultrasound is not indicated",
        "Reduce muscle guarding before core stabilisation (flexion bias)."),
    "Stenosis (Lumbar)": (
        "Hot Pack",
        "15-20 min over the lumbar paraspinals | Ultrasound is not indicated",
        "Reduce muscle guarding before flexion-based exercises."),
    "Whiplash Injury": (
        "Not indicated (acute phase)",
        "Avoid in the first 72 h | Later (optional): 3 MHz | Continuous | 1.0 W/cm2 | 5 min over the upper trapezius | Never over the anterior neck",
        "Early gentle ROM, deep neck flexor training and posture education."),
}



US_RULES.update({
    "Quadriceps Muscle Strain": (
        "Therapeutic Ultrasound (Optional, subacute)",
        "1 MHz | Pulsed 20% at 1.0 W/cm2 (subacute) or Continuous 1.0-1.5 W/cm2 (chronic tightness) | 5-8 min | 3x/week | Avoid in the first 48-72 h (hematoma)",
        "Support healing and extensibility before progressive loading."),
    "Osteoporosis": (
        "Not indicated",
        "Avoid thermal ultrasound over the spine and fragile bone sites",
        "Weight-bearing and resistance exercise, balance training and posture education."),
    "Post-COVID-19 Rehabilitation": NONE3,
    "Stress Fracture (Post-Immobilization)": (
        "Not indicated",
        "Avoid conventional therapeutic ultrasound over an unhealed stress fracture",
        "Graded return to loading as cleared by the physician."),
    "Anterior Shoulder Instability": (
        "Not indicated",
        "No role in stabilisation rehab; avoid thermal doses over an irritable joint",
        "Rotator cuff and scapular stabilisation, proprioception and graded return to activity."),
    "Pulmonary Fibrosis": NONE3,
    "Cervical Radiculopathy": (
        "Ultrasound (optional)",
        "3 MHz | Continuous | 1.0 W/cm2 | 5 min over the upper trapezius/levator scapulae | Never over the anterior neck or directly over the irritated nerve root",
        "Relax muscle guarding before mobilization and nerve gliding. Adjunct only; evidence is weak."),
    "Fall Risk in Older Adults": NONE3,
    "Greater Trochanteric Pain Syndrome": (
        "Therapeutic Ultrasound (Optional)",
        "1 MHz | Pulsed 20% | 1.0 W/cm2 | 5-8 min over the greater trochanter | 3x/week",
        "Short-term pain relief. Load management and hip abductor strengthening are the primary treatment."),
    "Hip Osteoarthritis": (
        "Not routinely indicated",
        "Limited evidence and the joint is deep | Avoid over a hip prosthesis",
        "Exercise therapy, education and weight management."),
    "Lumbar Disc Herniation": (
        "Hot Pack / Ultrasound (optional)",
        "1 MHz | Continuous | 1.0-1.5 W/cm2 | 5-8 min over the paraspinal muscles | 3x/week | Not over the spinal canal | Avoid with progressive neurological deficit",
        "Reduce muscle guarding before directional-preference exercises. Adjunct only."),
    "Medial Epicondylitis": (
        "Therapeutic Ultrasound (Pulsed)",
        "3 MHz | Pulsed 20% (acute) or Continuous 1.0 W/cm2 (chronic) | 0.8-1.0 W/cm2 pulsed | 5 min over the common flexor origin | Keep away from the ulnar nerve at the medial elbow | 3x/week",
        "Stimulate tendon repair and reduce pain. Adjunct to progressive loading."),
    "Patellar Tendinopathy (Jumper's Knee)": (
        "Therapeutic Ultrasound (Pulsed)",
        "3 MHz | Pulsed 20% | 0.5-1.0 W/cm2 | 3-5 min over the inferior pole of the patella | 3x/week",
        "Adjunct for pain. Progressive tendon loading (isometric to heavy slow resistance) is the primary treatment."),
    "Post-Coronary Artery Bypass Grafting (CABG)": NONE3,
    "Rotator Cuff Tear (Partial)": (
        "Therapeutic Ultrasound (Optional adjunct)",
        "3 MHz (1 MHz if deep) | Pulsed 20% | 0.5-1.0 W/cm2 | 5 min over the supraspinatus tendon | 3x/week",
        "Pain relief only. Evidence for healing a tear is limited; progressive strengthening is the primary treatment."),
    "Sacroiliac Joint Dysfunction": (
        "Therapeutic Ultrasound (Optional)",
        "1 MHz | Continuous | 1.0-1.5 W/cm2 | 5-8 min over the SI region and gluteal muscles | 3x/week | Avoid in pregnancy",
        "Reduce muscle guarding before stabilisation exercises. Adjunct only."),
    "Subacromial Impingement": (
        "Therapeutic Ultrasound (Pulsed)",
        "1 MHz (3 MHz if thin) | Pulsed 20% | 0.5-1.0 W/cm2 | 5 min around the subacromial space | 3x/week",
        "Adjunct for pain relief. Scapular control and cuff strengthening are the primary treatment."),
    "Supraspinatus Tendinopathy": (
        "Therapeutic Ultrasound (Pulsed to Continuous)",
        "1 MHz (3 MHz in thin patients) | Acute: Pulsed 20% at 0.5-1.0 W/cm2 | Chronic: Continuous 1.0-1.5 W/cm2 | 5-8 min | 3x/week",
        "Promote tendon healing and pain relief. Adjunct to progressive loading."),
    "Developmental Delay": (
        "Not indicated",
        "Not used in infants and young children",
        "Handling, positioning, play-based developmental activities and family education."),
    "Vestibular Hypofunction": NONE3,
    "Chronic Heart Failure (Stable)": NONE3,
})


# بدائل الكهرباء للحالات اللي كان فيها Ultrasound مكتوب غلط في خانة الكهرباء
TENS_CONV = (
    "TENS (Conventional)",
    "80-100 Hz | 100-200 us | Sensory-level intensity | 20-30 min | Daily",
    "Pain relief (gate-control mechanism)")


EST_OVERRIDES = {
    "Carpal Tunnel Syndrome": TENS_CONV,
    "Plantar Fasciitis": TENS_CONV,
    "Rotator Cuff Tendinitis": TENS_CONV,
    "Achilles Tendinitis": TENS_CONV,
    "Piriformis Syndrome": TENS_CONV,
    "De Quervain's Tenosynovitis": TENS_CONV,
    "Temporomandibular Joint Dysfunction": TENS_CONV,
    "Bicipital Tendinitis": TENS_CONV,
}



def _norm_name(s):
    s = (s or '').strip().lower()
    for a, b in (('\u2019', "'"), ('\u2018', "'"), ('\u2013', '-'), ('\u2014', '-'), ('\u00e9', 'e')):
        s = s.replace(a, b)
    return s



def find_rule_key(name):
    """يطابق اسم الحالة مع المفتاح (مطابقة تامة ثم مطابقة جزئية)."""
    n = _norm_name(name)
    if not n:
        return None
    for k in US_RULES:
        if _norm_name(k) == n:
            return k
    n_base = n.split('(')[0].strip()
    for k in US_RULES:
        k_low = _norm_name(k)
        k_base = k_low.split('(')[0].strip()
        if k_base and (k_base in n or (n_base and n_base in k_low)):
            return k
    return None



def apply_us_rule(p):
    key = find_rule_key(p.disease_name)
    if not key:
        return False
    p.us_type, p.us_params, p.us_role = US_RULES[key]
    est = EST_OVERRIDES.get(key)
    if est and (p.estim_type or '').strip().lower() in ('us', 'ultrasound', 'ultrasound/other'):
        p.estim_type, p.estim_params, p.estim_role = est
    return True
